import json
from pathlib import Path
import re
import time

from jira import JIRA
from jira.exceptions import JIRAError
import pytest
from wait_for import TimedOutError, wait_for

from robottelo.config import settings
from robottelo.constants import (
    JIRA_CLOSED_STATUSES,
    JIRA_COMMON_FIELDS,
    JIRA_ONQA_STATUS,
    JIRA_OPEN_STATUSES,
    JIRA_WONTFIX_RESOLUTIONS,
)
from robottelo.logging import logger

FIELD_EXTRACTORS = {
    "key": lambda issue: issue.key.upper(),
    "status": lambda issue: issue.fields.status.name if issue.fields.status else "",
    "labels": lambda issue: list(issue.fields.labels or []),
    "fixVersions": lambda issue: [
        name
        for version in getattr(issue.fields, "fixVersions", None) or []
        if isinstance(name := getattr(version, "name", None), str) and name.strip()
    ],
    "resolution": lambda issue: issue.fields.resolution.name if issue.fields.resolution else "",
    "customfield_10978": lambda issue: (
        issue.renderedFields.customfield_10978 if issue.renderedFields else ""
    ),
}


def _issue_to_flat_dict(issue, out_fields):
    """Build a flat dict from a jira Issue object using attribute access."""
    result = {}
    for field in out_fields:
        if field in FIELD_EXTRACTORS:
            result[field] = FIELD_EXTRACTORS[field](issue)
        else:
            result[field] = getattr(issue.fields, field, None)
    return result


def _normalize_reference(issue_id):
    return str(issue_id).strip().upper()


class JiraStatusCache:
    """Handles caching of Jira issue statuses to reduce API calls.
    This class manages a local cache of Jira issue data, allowing for
    efficient retrieval and storage of issue statuses. The cache is
    periodically cleaned to remove expired entries based on a configurable
    time-to-live (TTL) value.
    """

    def __init__(self):
        self.cache_file = Path(settings.jira.cache_file)
        self.cache_ttl_days = settings.jira.cache_ttl_days
        self.cache = self._load_cache()

    def _load_cache(self):
        if self.cache_file.exists():
            logger.debug(f"Loading Jira cache from {self.cache_file}")
            data = json.loads(self.cache_file.read_text())
            self._clean_expired_entries(data)
            logger.debug(f"Loaded {len(self.cache)} entries from Jira cache")
            return self.cache
        logger.debug("Jira cache file does not exist, using empty cache")
        return {}

    def get(self, issue_id):
        return self.cache.get(_normalize_reference(issue_id))

    def get_many(self, issue_ids):
        results = {issue_id: self.get(issue_id) for issue_id in issue_ids}
        logger.debug(
            f"Retrieved {sum(1 for v in results.values() if v is not None)} entries from cache"
        )
        return results

    def update(self, issue_id, data):
        self.cache[_normalize_reference(issue_id)] = data | {"timestamp": time.time()}

    def save(self):
        logger.debug(f"Saving {len(self.cache)} entries to Jira cache file")
        self.cache_file.write_text(json.dumps({"issues": self.cache}))

    def _clean_expired_entries(self, data):
        now = time.time()
        ttl = self.cache_ttl_days * 86400
        old_count = len(data.get("issues", {}))
        self.cache = {
            _normalize_reference(key): value
            for key, value in data.get("issues", {}).items()
            if now - value.get("timestamp", 0) <= ttl
        }
        logger.debug(f"Cleaned expired cache entries: {old_count} → {len(self.cache)}")


# Create a global instance of JiraStatusCache
jira_cache = JiraStatusCache()


def is_open_jira(issue_id):
    """Check if specific Jira is open (uses pytest.issue_data, jira_cache, or API).

    :param issue_id: The Jira key or numeric ID
    :type issue_id: str or int
    """
    issue_id = _normalize_reference(issue_id)
    return _is_open(issue_id, try_from_cache(issue_id, refresh=_can_use_fix_versions))


def _is_open(issue_id, issue):
    if issue.get("is_open") is not None:  # issue has been already processed
        return issue["is_open"]

    jira = follow_duplicates(issue)
    status = jira.get('status', '')
    resolution = jira.get('resolution', '')
    logger.debug(f"{issue_id} Jira status is '{status}' and resolution is '{resolution}'")
    # Jira is explicitly in OPEN status
    if status in JIRA_OPEN_STATUSES:
        return True

    if status not in JIRA_CLOSED_STATUSES and status != JIRA_ONQA_STATUS:
        return True
    if not _is_satellite_issue(issue_id, issue, jira) or (
        status in JIRA_CLOSED_STATUSES and resolution in JIRA_WONTFIX_RESOLUTIONS
    ):
        return False

    release = _tested_release()
    if release is None:
        logger.debug(f"{issue_id} using Jira status: missing or invalid tested release")
        return False

    names = jira.get('fixVersions')
    fixes = [fix for name in names or [] if (fix := _parse_release(name, jira_name=True))]
    if not fixes:
        reason = "no usable fix versions" if names else "missing or empty fix versions"
        logger.debug(f"{issue_id} using Jira status: {reason}")
        return False

    return not any(fix[:2] == release[:2] and fix[2] <= release[2] for fix in fixes)


def _parse_release(value, *, jira_name=False):
    if isinstance(value, str):
        prefix = r'(?:(?:Red Hat )?Satellite )?' if jira_name else ''
        if match := re.fullmatch(prefix + r'([0-9]+)\.([0-9]+)\.([0-9]+)', value.strip(), re.I):
            return tuple(map(int, match.groups()))
    return None


def _is_satellite_issue(issue_id, issue, terminal):
    root_key = issue.get('key') or issue_id
    terminal_key = terminal.get('key') or root_key
    return root_key.upper().startswith('SAT-') and terminal_key.upper().startswith('SAT-')


def are_all_jira_open(issue_ids):
    """Check if all given Jira issues are open."""
    return all(is_open_jira(issue_id) for issue_id in issue_ids)


def are_any_jira_open(issue_ids):
    """Check if any of the given Jira issues is open."""
    return any(is_open_jira(issue_id) for issue_id in issue_ids)


def should_deselect_jira(issue_id):
    """Check if test should be deselected based on marked issue_id."""
    jira = try_from_cache(issue_id)
    if jira.get("is_deselected") is not None:  # issue has been already processed
        return jira["is_deselected"]

    jira = follow_duplicates(jira)

    return (
        jira.get('status') in JIRA_CLOSED_STATUSES
        and jira.get('resolution') in JIRA_WONTFIX_RESOLUTIONS
    )


def follow_duplicates(jira):
    """recursively load the duplicate data

    :param jira: Jira response from Jira REST API
    """
    if jira.get('dupe_data'):
        jira = follow_duplicates(jira['dupe_data'])
    return jira


def needs_fix_versions(issue_id, issue):
    """Whether this legacy raw record needs Jira fix-version metadata."""
    terminal = follow_duplicates(issue)
    return (
        _is_satellite_issue(issue_id, issue, terminal)
        and issue.get('is_open') is None
        and terminal.get('is_open') is None
        and terminal.get('status') is not None
        and 'fixVersions' not in terminal
        # The requested key cannot refresh an anonymous duplicate's terminal issue.
        and (not issue.get('dupe_data') or bool(terminal.get('key')))
    )


def _can_use_fix_versions(issue_id, issue):
    terminal = follow_duplicates(issue)
    status = terminal.get('status')
    return (
        needs_fix_versions(issue_id, issue)
        and _tested_release() is not None
        and (status == JIRA_ONQA_STATUS or status in JIRA_CLOSED_STATUSES)
        and not (
            status in JIRA_CLOSED_STATUSES
            and terminal.get('resolution') in JIRA_WONTFIX_RESOLUTIONS
        )
    )


def _tested_release():
    version = getattr(getattr(settings, 'server', None), 'version', None)
    return _parse_release(getattr(version, 'release', None))


def try_from_cache(issue_id, *, refresh=None):
    """Prefer collection data, then the Jira cache, then the API."""
    issue_id = _normalize_reference(issue_id)
    issue = (getattr(pytest, 'issue_data', None) or {}).get(issue_id)
    if issue and (issue.get('key') or issue.get('status') is not None or issue.get('dupe_data')):
        if refresh is None or not refresh(issue_id, issue):
            return issue
        return get_single_jira(issue_id, {issue_id: issue}, refresh=refresh)
    return get_single_jira(issue_id, refresh=refresh)


# Keep unsuccessful refreshes out of the JSON cache.
FAILED_REFRESHES = set()
SINGLE_MISS_DEFAULTS = {}


def _jira_client():
    """Create a JIRA client with basic auth (email and api_key)."""
    return JIRA(
        server=settings.jira.url,
        basic_auth=(settings.jira.email, settings.jira.api_key),
    )


def get_jira(issue_ids, fields=None, expand='renderedFields', max_results=100):
    """Retrieve Jira issues for the given list of issue keys/IDs and fields.

    :param issue_ids: Jira issue ids to get data for
    :type issue_ids: list
    :param fields: The custom fields in query to retrieve the data for
    :type fields: list
    :param expand: extra information to fetch inside each resource
    :type fields: str
    :param max_results: Maximum number of issues to return.
    :type max_results: int
    :returns: List of Issue objects from the jira library
    :rtype: list
    """
    fields_str = ','.join(fields) if fields else None

    def _search():
        jira = _jira_client()
        all_issues = []
        for i in range(0, len(issue_ids), max_results):
            batch = issue_ids[i : i + max_results]
            jql = ' OR '.join([f"id = {issue_id}" for issue_id in batch])
            issues = jira.search_issues(
                jql_str=jql, fields=fields_str, expand=expand, maxResults=max_results
            )
            all_issues.extend(issues)
        return all_issues

    return _jira_request(_search)


def _jira_request(request):
    def _make_request():
        try:
            return request()
        except JIRAError as err:
            if getattr(err, 'status_code', None) == 429:
                logger.warning("Hit Jira API rate limit (429). Will retry after wait period.")
            raise

    try:
        return wait_for(
            _make_request,
            timeout=80,
            delay=20,
            attempts=4,
            handle_exception=True,
        ).out
    except TimedOutError as err:
        logger.error(f"Maximum retries reached when accessing Jira API: {err}")
        raise


def _fetch_jira_by_reference(targets, fields):
    requested = set(targets)
    fetched = {}
    for issue in get_jira(targets, fields):
        if issue is None:
            continue
        matches = requested.intersection((issue.key.upper(), str(getattr(issue, 'id', ''))))
        if matches:
            fetched.update(dict.fromkeys(matches, _issue_to_flat_dict(issue, fields)))

    client = None
    fields_str = ','.join(fields)

    def _resolve_key(key):
        nonlocal client
        if client is None:
            client = _jira_client()
        try:
            return client.issue(key, fields=fields_str, expand='renderedFields')
        except JIRAError as err:
            if err.status_code != 404:
                raise
            return None

    # A search result does not identify which old key matched it. Resolve only
    # unmatched keys individually; numeric IDs are already unambiguous in search results.
    for key in targets:
        if key in fetched or key.isdecimal():
            continue
        try:
            issue = _jira_request(lambda key=key: _resolve_key(key))
        except TimedOutError:
            continue
        if issue is not None:
            fetched[key] = _issue_to_flat_dict(issue, fields)
    return fetched


def _merge_terminal(issue, data):
    if issue.get('dupe_data'):
        return issue | {'dupe_data': _merge_terminal(issue['dupe_data'], data)}
    return issue | data


def get_data_jira(
    issue_ids,
    cached_data=None,
    jira_fields=None,
    *,
    refresh=needs_fix_versions,
    tolerate_timeout=False,
):
    """Return available issue records in request order, with their canonical Jira keys."""
    data = _get_data_jira(
        issue_ids, cached_data, jira_fields, refresh=refresh, tolerate_timeout=tolerate_timeout
    )
    return list(data.values())


def _get_data_jira(issue_ids, cached_data, jira_fields, *, refresh, tolerate_timeout):
    fields = list(dict.fromkeys([*(jira_fields or JIRA_COMMON_FIELDS), 'key', 'fixVersions']))
    issue_ids = dict.fromkeys(map(_normalize_reference, issue_ids))
    cached_data = {_normalize_reference(key): value for key, value in (cached_data or {}).items()}
    results = {}
    pending = {}
    missing = []
    dirty = False

    for key in issue_ids:
        cached = jira_cache.get(key)
        issue = cached_data.get(key) or cached
        if not issue:
            missing.append(key)
            continue
        results[key] = issue | {'key': (issue.get('key') or key).upper()}
        if refresh is None or not refresh(key, issue):
            continue

        terminal = follow_duplicates(issue)
        target = (terminal.get('key') or key).upper()
        prior = follow_duplicates(cached or {})
        if (prior.get('key') or key).upper() != target or prior.get('is_open') is not None:
            prior = {}
        complete = prior if 'fixVersions' in prior else jira_cache.get(target)
        if complete and 'fixVersions' in complete and not complete.get('dupe_data'):
            data = {
                field: value
                for field, value in complete.items()
                if field not in {'used_in', 'is_deselected'}
            }
            results[key] = _merge_terminal(results[key], data)
            if prior and needs_fix_versions(key, cached):
                jira_cache.update(key, _merge_terminal(cached, data))
                dirty = True
        else:
            pending[key] = (target, prior)

    refresh_targets = {target: None for target, _ in pending.values()}
    targets = missing + [
        target
        for target in refresh_targets
        if target not in FAILED_REFRESHES and target not in missing
    ]
    fetched = {}
    if targets and settings.jira.email and settings.jira.api_key:
        assert not {'is_open', 'version'}.intersection(fields)
        if pending:
            # Status and fix versions must come from the same issue snapshot.
            fields = list(dict.fromkeys([*fields, *JIRA_COMMON_FIELDS]))
        try:
            fetched = _fetch_jira_by_reference(targets, fields)
        except TimedOutError:
            FAILED_REFRESHES.update(refresh_targets)
            if missing and not tolerate_timeout:
                raise
        FAILED_REFRESHES.update(refresh_targets.keys() - fetched.keys())
    elif missing:
        logger.warning(
            "Config file is missing either jira email or api_key. Provide Jira email and api_key or a jira_cache.json."
        )
        fetched = {key: get_default_jira(key) for key in missing}

    canonical = {data['key']: data for data in fetched.values()}
    for key, data in (canonical | fetched).items():
        if key not in pending:
            jira_cache.update(key, (jira_cache.get(key) or {}) | data)
    results.update({key: fetched[key] for key in missing if key in fetched})

    for key, (target, prior) in pending.items():
        if 'fixVersions' not in fetched.get(target, {}):
            continue
        cached = jira_cache.get(key) or {}
        terminal = follow_duplicates(results[key])
        results[key] = _merge_terminal(results[key], prior | terminal | fetched[target])
        # The usage collection is local to pytest, not part of the Jira cache.
        raw = {field: value for field, value in results[key].items() if field != 'used_in'}
        cache_base = {} if cached.get('is_open') is not None else cached
        jira_cache.update(key, cache_base | raw)

    if dirty or fetched:
        jira_cache.save()
    return {key: results[key] for key in issue_ids if key in results}


def get_single_jira(issue_id, cached_data=None, *, refresh=None):
    """Look up one issue using the same fetch and refresh path as bulk requests."""
    issue_id = _normalize_reference(issue_id)
    if not cached_data and not jira_cache.get(issue_id) and issue_id in SINGLE_MISS_DEFAULTS:
        return SINGLE_MISS_DEFAULTS[issue_id]
    try:
        if data := get_data_jira([issue_id], cached_data, refresh=refresh):
            return data[0]
    except TimedOutError:
        logger.warning(f"Failed to fetch data for {issue_id} after retries. Using default.")
    return SINGLE_MISS_DEFAULTS.setdefault(issue_id, get_default_jira(issue_id))


def get_blocker_snapshot(issue_ids):
    """Resolve blocker decisions once, including legacy status and true-miss fallbacks."""
    keys = dict.fromkeys(map(_normalize_reference, issue_ids), True)
    data = _get_data_jira(keys, None, None, refresh=_can_use_fix_versions, tolerate_timeout=True)
    keys.update({key: _is_open(key, issue) for key, issue in data.items()})
    return keys


def get_default_jira(issue_id):  # pragma: no cover
    """This is the default Jira data when it is not possible to reach Jira api"""
    return {
        "key": issue_id,
        "is_open": True,
        "is_deselected": False,
        "status": "",
        "resolution": "",
        "error": "missing jira email/api_key",
    }


def add_comment_on_jira(
    issue_id,
    comment,
    comment_type=settings.jira.comment_type,
    comment_visibility=settings.jira.comment_visibility,
    labels=None,
):
    """Adds a new comment to a Jira issue.

    :param issue_id: Jira issue id, ex. SAT-12232
    :type issue_id: str
    :param comment: Comment to add on the issue.
    :type comment: str
    :param comment_type: Type of comment to add.
    :type comment_type: str
    :param comment_visibility: Comment visibility
    :type comment_visibility: str
    :param labels: Add/Remove Jira labels, ex. [{'add':'tests_passed'},{'remove':'tests_failed'}]
    :type labels: list
    :returns: Comment response from Jira API
    :rtype: dict
    """
    issue_id = issue_id.strip()
    if settings.jira.enable_comment != bool(getattr(pytest, 'jira_comments', False)):
        logger.warning(
            'Jira comments are currently disabled for this run. '
            'To enable it, please set "enable_comment" to "true" in "config/jira.yaml '
            'and provide --jira-comments pytest option."'
        )
        return None

    jira = _jira_client()

    if labels:
        logger.debug(f"Updating labels for {issue_id} issue. \n labels: \n {labels}")
        issue_url = f"{settings.jira.url}/rest/api/latest/issue/{issue_id}"
        response = jira._session.put(issue_url, json={"update": {"labels": labels}})
        response.raise_for_status()

    logger.debug(f"Adding a new comment on {issue_id} Jira issue. \n comment: \n {comment}")
    url = f"{settings.jira.url}/rest/api/latest/issue/{issue_id}/comment"
    payload = {
        "body": comment,
        "visibility": {
            "type": comment_type,
            "value": comment_visibility,
        },
    }
    response = jira._session.post(url, json=payload)
    response.raise_for_status()
    return response.json()
