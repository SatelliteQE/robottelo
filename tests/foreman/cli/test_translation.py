"""Tests for verifying translation completeness on Satellite.

:Requirement: Localization And Internationalization

:CaseAutomation: Automated

:CaseComponent: LocalizationandInternationalization

:team: Dragonfly

:CaseImportance: High
"""

import os
import re
import shlex
import tempfile

from packaging.version import Version
import pytest

from robottelo.config import settings
from robottelo.constants import SUPPORTED_LANGUAGES

LOCALE_DIRS = ('/usr/share/gems/gems/hammer_cli*/locale/',)
CONTAINER_LOCALE_DIRS = (
    '/usr/share/foreman/locale/',
    '/usr/share/gems/gems/{katello,foreman}*/locale/',
)


@pytest.fixture(scope='module', autouse=True)
def setup_tools(module_target_sat, translations_are_supported):
    """Ensure the gettext package (msgfmt, msgattrib, msgcmp) is available on the Satellite.

    If gettext is missing, install it from a repository (gpgcheck disabled) passed on the
    command line, so no persistent repo configuration is left behind.
    """
    if not translations_are_supported:
        return

    if module_target_sat.execute('rpm -q gettext').status == 0:
        return

    repo_url = settings.repos.get(f'rhel{module_target_sat.os_version.major}_os')['baseos']
    module_target_sat.install_rpm_from_repo('gettext', repo_url, raise_exception=True)


@pytest.fixture(scope='module')
def translations_are_supported(module_target_sat):
    """Determine whether translations are expected to be complete on this Satellite build.

    Stream builds are excluded. For z-stream builds, translations are considered supported
    once the foreman package has reached release candidate 2 (``rc2`` in the RPM release field)
    or a z-stream release (micro version greater than 0).
    """
    if settings.server.version.release == 'stream':
        return False

    result = module_target_sat.execute(
        'podman exec foreman rpm -q --qf "%{VERSION} %{RELEASE}" foreman'
    )
    foreman_version, foreman_release = result.stdout.split()
    return 'rc2' in foreman_release.lower() or Version(foreman_version).micro > 0


@pytest.fixture(params=SUPPORTED_LANGUAGES)
def supported_language(request):
    return request.param


@pytest.fixture(scope='module')
def collected_locale_dirs(module_target_sat, translations_are_supported):
    """Collect .po/.pot translation files from the foreman container onto the Satellite host.

    Returns the list of locale directories to search: the host-native ones plus the
    directories where the container's translation files were extracted. The remote
    extraction directory is removed during teardown.
    """
    if not translations_are_supported:
        yield []
        return

    with tempfile.TemporaryDirectory() as container_collect_dir:
        try:
            collection_files = ' '.join(
                os.path.join(dir_, '{*/*.po,*.pot}') for dir_ in CONTAINER_LOCALE_DIRS
            )
            collect_files = (
                'set -o pipefail && '
                f'mkdir -p {container_collect_dir} && '
                f'cd {container_collect_dir} && '
                f'podman exec foreman bash -c "tar -czf - {collection_files}" | tar -xzvf -'
            )
            result = module_target_sat.execute(collect_files)
            assert result.status == 0, (
                f'Failed to collect translation files from foreman container: {result.stderr}'
            )
            yield list(LOCALE_DIRS) + [
                f'{container_collect_dir}{dir_}' for dir_ in CONTAINER_LOCALE_DIRS
            ]
        finally:
            module_target_sat.execute(f'rm -rf {container_collect_dir}')


@pytest.mark.foremanctl
def test_positive_check_missing_translations(
    module_target_sat, supported_language, translations_are_supported, collected_locale_dirs
):
    """Verify that all translation files have 100% translated messages
    and are complete relative to their templates.

    :id: f33c2ad0-02fd-4d50-b1a9-9b6c66a23700

    :parametrized: yes

    :Verifies: SAT-32747

    :steps:
        1. Find all .po translation files on the Satellite.
        2. Run ``msgfmt --statistics`` on each file to detect untranslated messages.
        3. For files with untranslated messages, run ``msgattrib --untranslated``
           to list them.
        4. Find all .pot template files and compare each .po file against its
           template using ``msgcmp`` to detect missing translations.

    :expectedresults:
        1. All translation files are found on the Satellite.
        2. No translation file contains untranslated messages.
        3. No translation file is missing strings defined in its template.

    :CaseImportance: Medium
    """
    if not translations_are_supported:
        pytest.skip(
            "Translations are not supported in stream builds or before z-stream RC#2 build."
        )

    # Step 1: Find all .po translation files for the given language
    po_search_dirs = ' '.join(
        os.path.join(dir_, supported_language, '') for dir_ in collected_locale_dirs
    )
    find_po = f"find {po_search_dirs} -name '*.po'"
    result = module_target_sat.execute(find_po)
    assert result.status == 0, f'Failed to search for .po files: {result.stderr}'
    po_files = result.stdout.strip().splitlines()
    assert po_files, 'No .po translation files found on the Satellite'

    # Step 2 & 3: Check each .po file for untranslated messages
    untranslated_report = {}
    for po_file in po_files:
        stats = module_target_sat.execute(
            f'msgfmt -v --statistics -o /dev/null {shlex.quote(po_file)}'
        )
        assert stats.status == 0, f'Failed to analyze file {po_file}: {stats.stderr}'
        if 'untranslated' in stats.stderr:
            details = module_target_sat.execute(
                f'msgattrib --untranslated --indent --no-wrap {shlex.quote(po_file)}'
            )
            untranslated_report[po_file] = {
                'statistics': stats.stderr.strip(),
                'messages': '\n'.join(
                    [line for line in details.stdout.splitlines() if not line.startswith('#')]
                ),
            }

    # Step 4: Compare .po files against their .pot templates
    find_pot = f"find {' '.join(collected_locale_dirs)} -name '*.pot'"
    result = module_target_sat.execute(find_pot)
    assert result.status == 0, f'Failed to search for .pot files: {result.stderr}'
    pot_files = result.stdout.strip().splitlines()
    assert pot_files, 'No .pot template files found on the Satellite'

    template_failures = {}
    for pot_file in pot_files:
        locale_dir = os.path.dirname(pot_file)
        pot_name = os.path.splitext(os.path.basename(pot_file))[0]

        related_pos = [po for po in po_files if po.startswith(locale_dir) and pot_name in po]
        for po_file in related_pos:
            cmp_result = module_target_sat.execute(
                f'msgcmp {shlex.quote(po_file)} {shlex.quote(pot_file)}'
            )
            not_defined = []
            for line in cmp_result.stderr.splitlines():
                if f'not defined in {po_file}' in line:
                    match = re.search(r':(\d+):', line)
                    line_number = int(match.group(1)) if match else 0
                    pot_line = ''
                    if line_number:
                        get_line_result = module_target_sat.execute(
                            f"sed -n '{line_number - 1}p' {shlex.quote(pot_file)}"
                        )
                        pot_line = get_line_result.stdout.strip()
                    not_defined.append((pot_line, line.strip()))
            if not_defined:
                template_failures[po_file] = not_defined

    errors = []
    if untranslated_report:
        summary = '\n'.join(
            f"{info['statistics']}\n{info['messages']}\n" for info in untranslated_report.values()
        )
        errors.append(f'Files with untranslated messages:\n{summary}')
    if template_failures:
        lines = []
        for po_file, entries in template_failures.items():
            lines.append(f'{po_file}:')
            for pot_line, msg in entries:
                lines.append(f'  {msg}\n    {pot_line}')
        errors.append('Files with missing translations relative to template:\n' + '\n'.join(lines))

    if any(
        'katello' in line and '3 untranslated messages' in line
        for error in errors
        for line in error.splitlines()
    ):
        pytest.xfail(
            'Expected untranslated messages in Katello. For more details see '
            'https://redhat.atlassian.net/browse/SAT-51562?focusedCommentId=19705002'
        )

    assert not errors, '\n\n'.join(errors)
