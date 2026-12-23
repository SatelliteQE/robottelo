import datetime
from fnmatch import fnmatch
import inspect
from pathlib import Path
import re
import tokenize

import pytest

from robottelo.config import settings
from robottelo.hosts import get_sat_rhel_version
from robottelo.logging import collection_logger as logger
from robottelo.utils import parse_comma_separated_list
from robottelo.utils.issue_handlers.jira import are_any_jira_open, get_blocker_snapshot

FMT_XUNIT_TIME = '%Y-%m-%dT%H:%M:%S'
IMPORTANCE_LEVELS = []
selected = []
deselected = []


def pytest_addoption(parser):
    """Add CLI options related to Testimony token based mark collection"""
    parser.addoption(
        '--importance',
        help='Comma separated list of importance levels to include in test collection',
    )
    parser.addoption(
        '--component',
        help='Comma separated list of component names to include in test collection',
    )
    parser.addoption(
        '--team',
        help='Comma separated list of teams to include in test collection',
    )
    parser.addoption(
        '--blocked-by',
        type=parse_comma_separated_list,
        nargs='?',
        const=True,
        default=True,
        help='Comma separated list of Jiras to collect tests matching BlockedBy testimony marker. '
        'If no issue is provided all the tests with BlockedBy testimony marker will be processed '
        'and deselected if any issue is open.',
    )
    parser.addoption(
        '--verifies-issues',
        type=parse_comma_separated_list,
        nargs='?',
        const=True,
        default=False,
        help='Comma separated list of Jiras to collect tests matching Verifies testimony marker. '
        'If no issue is provided all the tests with Verifies testimony marker will be selected.',
    )


def pytest_configure(config):
    """Register markers related to testimony tokens"""
    for marker in [
        'importance: CaseImportance testimony token, use --importance to filter',
        'component: Component testimony token, use --component to filter',
        'team: Team testimony token, use --team to filter',
        'blocked_by: BlockedBy testimony token, use --blocked-by to filter',
        'verifies_issues: Verifies testimony token, use --verifies_issues to filter',
    ]:
        config.addinivalue_line("markers", marker)


component_regex = re.compile(
    # To match :CaseComponent: FooBar
    r'\s*:CaseComponent:\s*(?P<component>\S*)',
    re.IGNORECASE,
)

importance_regex = re.compile(
    # To match :CaseImportance: Critical
    r'\s*:CaseImportance:\s*(?P<importance>\S*)',
    re.IGNORECASE,
)

team_regex = re.compile(
    # To match :Team: Rocket
    r'\s*:Team:\s*(?P<team>\S*)',
    re.IGNORECASE,
)

blocked_by_regex = re.compile(
    # To match :BlockedBy: SAT-32932
    r'\s*:BlockedBy:\s*(?P<blocked_by>.*\S*)',
    re.IGNORECASE,
)

verifies_regex = re.compile(
    # To match :Verifies: SAT-32932
    r'\s*:Verifies:\s*(?P<verifies>.*\S*)',
    re.IGNORECASE,
)


def _blocker_keys(config):
    """Find blocker references without importing test modules on the controller."""
    markers = re.compile(r'\bpytest\.mark\.blocked_by\(([^)]*)\)')
    keys = set()
    file_patterns = config.getini('python_files')
    ignored_dirs = config.getini('norecursedirs')
    for arg in config.args:
        path = Path(arg.split('::', 1)[0])
        if not path.is_absolute():
            path = config.invocation_params.dir / path
        if path.is_dir():
            files = []
            for root, dirs, names in path.walk():
                dirs[:] = [name for name in dirs if not any(fnmatch(name, p) for p in ignored_dirs)]
                files.extend(
                    root / name for name in names if any(fnmatch(name, p) for p in file_patterns)
                )
        else:
            files = [path]
        for file in files:
            if file.suffix != '.py' or not file.is_file():
                continue
            with tokenize.open(file) as source_file:
                source = source_file.read()
            for match in blocked_by_regex.findall(source) + markers.findall(source):
                keys.update(key.upper() for key in re.findall(r'\b[A-Za-z]+-\d+\b', match))
    return sorted(keys)


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node):
    """Send every xdist worker the same Jira decisions before collection starts."""
    config = node.config
    if config.getoption('blocked_by') is not True:
        return
    if not hasattr(config, '_jira_blocker_snapshot'):
        config._jira_blocker_snapshot = get_blocker_snapshot(_blocker_keys(config))
    node.workerinput['jira_blockers'] = config._jira_blocker_snapshot


def handle_verification_issues(item, verifies_marker, verifies_issues):
    """Handles the logic for deselecting tests based on Verifies testimony token
    and --verifies-issues pytest option.
    """
    if verifies_issues:
        if not verifies_marker:
            log_and_deselect(item, '--verifies-issues')
            return False
        if isinstance(verifies_issues, list):
            verifies_args = verifies_marker.args[0]
            if all(issue not in verifies_issues for issue in verifies_args):
                log_and_deselect(item, '--verifies-issues')
                return False
    return True


def handle_blocked_by(item, blocked_by_marker, blocked_by, snapshot=None):
    """Handles the logic for deselecting tests based on BlockedBy testimony token
    and --blocked-by pytest option.
    """
    if isinstance(blocked_by, list):
        if not blocked_by_marker:
            log_and_deselect(item, '--blocked-by')
            return False
        if all(issue not in blocked_by for issue in blocked_by_marker.args[0]):
            log_and_deselect(item, '--blocked-by')
            return False
    elif isinstance(blocked_by, bool) and blocked_by_marker and blocked_by:
        issues = blocked_by_marker.args[0]
        # References computed at runtime are not visible to the source scan. Use the
        # normal true-miss default instead of making worker-dependent Jira requests.
        if (
            are_any_jira_open(issues)
            if snapshot is None
            else any(snapshot.get(issue.strip().upper(), True) for issue in issues)
        ):
            log_and_deselect(item, '--blocked-by')
            return False
    return True


def log_and_deselect(item, option):
    logger.debug(f'Deselected test {item.nodeid} due to "{option}" pytest option.')
    deselected.append(item)


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items, config):
    """Add markers and user_properties for testimony token metadata

    user_properties is used by the junit plugin, and thus by many test report systems
    Handle test function/class/module/session scope metadata coming from test docblocks
    Apply user_properties and pytest markers

    Markers for metadata use the testimony token name as the mark name
    The value of the token for the mark is the first mark arg

    Control test collection for custom options related to testimony metadata

    """
    # get RHEL version of the satellite
    rhel_version = get_sat_rhel_version().base_version
    sat_version = settings.server.version.get('release')
    snap_version = settings.server.version.get('snap', '')

    # split the option string and handle no option, single option, multiple
    # config.getoption(default) doesn't work like you think it does, hence or ''
    importance = [i.lower() for i in (config.getoption('importance') or '').split(',') if i != '']
    component = [c.lower() for c in (config.getoption('component') or '').split(',') if c != '']
    team = [a.lower() for a in (config.getoption('team') or '').split(',') if a != '']
    verifies_issues = config.getoption('verifies_issues')
    blocked_by = config.getoption('blocked_by')
    snapshot = getattr(config, 'workerinput', {}).get('jira_blockers')
    logger.info('Processing test items to add testimony token markers')
    for item in items:
        item.user_properties.append(
            ("start_time", datetime.datetime.now(datetime.UTC).strftime(FMT_XUNIT_TIME))
        )
        if item.nodeid.startswith('tests/robottelo/') and 'test_junit' not in item.nodeid:
            # Unit test, no testimony markers
            continue

        # apply the marks for importance, component, and team
        # Find matches from docstrings starting at smallest scope
        item_docstrings = [
            d
            for d in map(inspect.getdoc, (item.function, getattr(item, 'cls', None), item.module))
            if d is not None
        ]
        blocked_by_marks_to_add = []
        verifies_marks_to_add = []
        for docstring in item_docstrings:
            item_mark_names = [m.name for m in item.iter_markers()]
            # Add marker starting at smallest docstring scope
            # only add the mark if it hasn't already been applied at a lower scope
            doc_component = component_regex.findall(docstring)
            if doc_component and 'component' not in item_mark_names:
                item.add_marker(pytest.mark.component(doc_component[0].lower()))
            doc_importance = importance_regex.findall(docstring)
            if doc_importance and 'importance' not in item_mark_names:
                item.add_marker(pytest.mark.importance(doc_importance[0].lower()))
            doc_team = team_regex.findall(docstring)
            if doc_team and 'team' not in item_mark_names:
                item.add_marker(pytest.mark.team(doc_team[0].lower()))
            doc_verifies = verifies_regex.findall(docstring)
            if doc_verifies and 'verifies_issues' not in item_mark_names:
                verifies_marks_to_add.extend(str(b.strip()) for b in doc_verifies[-1].split(','))
            doc_blocked_by = blocked_by_regex.findall(docstring)
            if doc_blocked_by and 'blocked_by' not in item_mark_names:
                blocked_by_marks_to_add.extend(
                    str(b.strip()) for b in doc_blocked_by[-1].split(',')
                )
        if blocked_by_marks_to_add:
            item.add_marker(pytest.mark.blocked_by(blocked_by_marks_to_add))
        if verifies_marks_to_add:
            item.add_marker(pytest.mark.verifies_issues(verifies_marks_to_add))

        # add markers as user_properties so they are recorded in XML properties of the report
        markers_prop_data = []
        exclude_markers = ['parametrize', 'skipif', 'usefixtures', 'skip_if_not_set']
        for marker in item.iter_markers():
            property = marker.name
            if property in exclude_markers:
                continue
            if marker_val := next(iter(marker.args), None):
                property = '='.join([property, str(marker_val)])
            markers_prop_data.append(property)
            # Adding independent marker as a property
            item.user_properties.append((marker.name, marker_val))
        # Adding all markers as a single property
        item.user_properties.append(("markers", ", ".join(markers_prop_data)))

        # Version specific user properties
        item.user_properties.append(("BaseOS", rhel_version))
        item.user_properties.append(("SatelliteVersion", sat_version))
        item.user_properties.append(("SnapVersion", snap_version))

        # Network Type user property
        # Note:
        # We must convert the network type to a string
        # because the network type is a class object
        # and execnet/xdist will not serialize it
        # properly when running in parallel
        item.user_properties.append(("SatelliteNetworkType", str(settings.server.network_type)))

        # exit early if no filters were passed
        if importance or component or team:
            # Filter test collection based on CLI options for filtering
            # filters should be applied together
            # such that --component Repository --importance Critical --team rocket
            # only collects tests which have all three of these marks

            # https://github.com/pytest-dev/pytest/issues/1373  Will make this way easier
            # testimony requires both importance and component, this will blow up if its forgotten
            importance_marker = item.get_closest_marker('importance').args[0]
            if importance and importance_marker not in importance:
                logger.debug(
                    f'Deselected test {item.nodeid} due to "--importance {importance}",'
                    f'test has importance mark: {importance_marker}'
                )
                deselected.append(item)
                continue
            component_marker = item.get_closest_marker('component').args[0]
            if component and component_marker not in component:
                logger.debug(
                    f'Deselected test {item.nodeid} due to "--component {component}",'
                    f'test has component mark: {component_marker}'
                )
                deselected.append(item)
                continue
            team_marker = item.get_closest_marker('team').args[0]
            if team and team_marker not in team:
                logger.debug(
                    f'Deselected test {item.nodeid} due to "--team {team}",'
                    f'test has team mark: {team_marker}'
                )
                deselected.append(item)
                continue

        if verifies_issues or blocked_by:
            # Filter tests based on --verifies-issues and --blocked-by pytest options
            # and Verifies and BlockedBy testimony tokens.
            verifies_marker = item.get_closest_marker('verifies_issues', False)
            blocked_by_marker = item.get_closest_marker('blocked_by', False)
            if not handle_verification_issues(item, verifies_marker, verifies_issues):
                continue
            if not handle_blocked_by(item, blocked_by_marker, blocked_by, snapshot):
                continue
        selected.append(item)

    # selected will be empty if no filter option was passed, defaulting to full items list
    items[:] = selected if deselected else items
    config.hook.pytest_deselected(items=deselected)
