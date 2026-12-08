"""Test class for Remote Execution Management UI

:Requirement: Remoteexecution

:CaseAutomation: Automated

:CaseComponent: RemoteExecution

:Team: Endeavour

:CaseImportance: High

"""

from calendar import monthrange
from datetime import UTC, datetime, timedelta
import random
from time import sleep

from dateutil.relativedelta import FR, SU, relativedelta
from fauxfactory import gen_string
import pytest
from wait_for import wait_for

from robottelo import constants
from robottelo.config import settings
from robottelo.constants import FAKE_4_CUSTOM_PACKAGE
from robottelo.exceptions import CLIFactoryError
from robottelo.utils import ohsnap
from robottelo.utils.datafactory import filtered_datapoint, parametrized

# REX connect_by_ip / prefer_ipv6; curated IPv6 overlay.
pytestmark = pytest.mark.network_sensitive


def last_day_of_month(date):
    return monthrange(date.year, date.month)[1]


def last_friday_of_month(date):
    return (date + relativedelta(day=31, weekday=FR(-1))).day


def next_monthly_occurrence(now, day_of_month, hour):
    """Compute the next occurrence of a monthly cron pattern.

    ``day_of_month`` receives a date in the target month and returns the
    scheduled day for that month. If the resulting datetime is not in the
    future, the occurrence for the following month is returned instead.
    """
    occurrence = now.replace(day=1, hour=hour, minute=0, second=0, microsecond=0)
    occurrence = occurrence.replace(day=day_of_month(occurrence))
    if occurrence <= now:
        occurrence = occurrence + relativedelta(months=1, day=1)
        occurrence = occurrence.replace(day=day_of_month(occurrence))
    return occurrence.strftime('%Y/%m/%d %H:%M:%S')


def next_sunday_midnight(now):
    """Compute the next occurrence of a Sunday-midnight cron pattern.

    Cron weeks start on Monday, so on a Sunday the current day itself is the
    candidate occurrence and must be rolled forward if its midnight has
    already passed.
    """
    next_sunday = now + relativedelta(weekday=SU)
    if next_sunday <= now:
        next_sunday += timedelta(days=7)
    return f'{next_sunday:%Y/%m/%d} 00:00:00'


@filtered_datapoint
def valid_feature_names():
    """Returns a list of valid features and their descriptions"""
    return [
        {'label': 'katello_package_install', 'jt_name': 'Install Package - Katello Script Default'},
        {'label': 'katello_package_update', 'jt_name': 'Update Package - Katello Script Default'},
        {'label': 'katello_package_remove', 'jt_name': 'Remove Package - Katello Script Default'},
        {'label': 'katello_group_install', 'jt_name': 'Install Group - Katello Script Default'},
        {'label': 'katello_group_update', 'jt_name': 'Update Group - Katello Script Default'},
        {'label': 'katello_group_remove', 'jt_name': 'Remove Group - Katello Script Default'},
        {'label': 'katello_errata_install', 'jt_name': 'Install Errata - Katello Script Default'},
    ]


@pytest.fixture
def infra_host(request, target_sat, module_capsule_configured):
    infra_hosts = {'target_sat': target_sat, 'module_capsule_configured': module_capsule_configured}
    return infra_hosts[request.param]


def assert_job_invocation_result(
    sat, invocation_command_id, client_hostname, expected_result='success'
):
    """Asserts the job invocation finished with the expected result and fetches job output
    when error occurs. Result is one of: success, pending, error, warning"""
    result = sat.cli.JobInvocation.info({'id': invocation_command_id})
    try:
        assert result[expected_result] == '1'
    except AssertionError as err:
        raise AssertionError(
            'host output: {}'.format(
                ' '.join(
                    sat.cli.JobInvocation.get_output(
                        {'id': invocation_command_id, 'host': client_hostname}
                    )
                )
            )
        ) from err


def assert_job_invocation_status(sat, invocation_command_id, client_hostname, status):
    """Asserts the job invocation status and fetches job output when error occurs.
    Status is one of: queued, stopped, running, paused"""
    result = sat.cli.JobInvocation.info({'id': invocation_command_id})
    try:
        assert result['status'] == status
    except AssertionError as err:
        raise AssertionError(
            'host output: {}'.format(
                ' '.join(
                    sat.cli.JobInvocation.get_output(
                        {'id': invocation_command_id, 'host': client_hostname}
                    )
                )
            )
        ) from err


def create_remote_working_dir(host):
    """Create a directory on the host that is usable as a remote execution working directory
    and return its path"""
    path = f'/tmp/{gen_string("alpha")}'
    assert host.execute(f'mkdir {path}').status == 0
    assert host.execute(f'chcon --reference=/var/tmp {path}').status == 0
    return path


def assert_job_ran_in_directory(host, path, expected=True):
    """Assert whether a remote execution job left its working directory behind in path.
    Requires the remote_execution_cleanup_working_dirs setting to be disabled."""
    result = host.execute(f'ls -d {path}/foreman-ssh-cmd-*')
    if expected:
        assert result.status == 0, f'No remote execution working directory found in {path}'
    else:
        assert result.status != 0, f'Unexpected remote execution working directory found in {path}'


def ensure_capsule_has_lifecycle_environment(capsule, activation_key):
    """Ensure the capsule has the lifecycle environment from the activation key."""
    if activation_key.environment.id not in [
        env['id'] for env in capsule.nailgun_capsule.lifecycle_environments
    ]:
        capsule.nailgun_capsule.content_add_lifecycle_environment(
            data={'environment_id': activation_key.environment.id}
        )


class TestRemoteExecution:
    """Implements job execution tests in CLI."""

    @pytest.mark.pit_client
    @pytest.mark.pit_server
    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    def test_positive_run_default_job_template(
        self, module_org, rex_contenthost, module_target_sat
    ):
        """Run default template on host connected and list task

        :id: 811c7747-bec6-4a2d-8e5c-b5045d3fbc0d

        :expectedresults: Verify the job was successfully ran against the host
            and task can be listed by name and ID

        :BZ: 1647582, 1896628

        :customerscenario: true

        :Verifies: SAT-29062

        :parametrized: yes
        """
        client = rex_contenthost
        command = f'echo {gen_string("alpha")}'
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f'command={command}',
                'search-query': f"name ~ {client.hostname}",
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)
        task = module_target_sat.cli.Task.list_tasks({'search': command})[0]
        search = module_target_sat.cli.Task.list_tasks({'search': f'id={task["id"]}'})
        assert search[0]['action'] == task['action']
        out = module_target_sat.cli.JobInvocation.get_output(
            {
                'id': invocation_command['id'],
                'host': client.hostname,
                'organization-id': module_org.id,
            }
        )
        assert 'Exit' in out
        assert 'Internal Server Error' not in out
        #  SAT-29062
        hour = search[0]['started-at'].split(" ")[1].split(":")[0]
        search = module_target_sat.cli.Task.list_tasks(
            {'search': f'started_at > {hour}:00 and started_at < {int(hour) + 1}:00'}
        )
        assert task['id'] in [t['id'] for t in search], "task not found in expected time range"

    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    def test_negative_run_default_job_template(
        self, module_org, rex_contenthost, module_target_sat
    ):
        """Confirm that job status is correct if remote action fails

        :id: b6229222-26cf-46bd-bbf6-46814cafd085

        :expectedresults: Verify the job exits as expected

        :Verifies: SAT-28435

        :parametrized: yes
        """
        client = rex_contenthost
        command = 'exit 23'
        with pytest.raises(CLIFactoryError) as error:
            module_target_sat.cli_factory.job_invocation(
                {
                    'job-template': 'Run Command - Script Default',
                    'inputs': f'command={command}',
                    'search-query': f"name ~ {client.hostname}",
                }
            )
        assert 'A sub task failed' in error.value.args[0]
        task = module_target_sat.cli.Task.list_tasks({'search': command})[0]
        search = module_target_sat.cli.Task.list_tasks({'search': f'id={task["id"]}'})
        assert search[0]['action'] == task['action']
        job_id = [
            job['id']
            for job in module_target_sat.cli.JobInvocation.list()
            if job['description'] == f'Run {command}'
        ][0]
        out = module_target_sat.cli.JobInvocation.get_output(
            {
                'id': job_id,
                'host': client.hostname,
                'organization-id': module_org.id,
            }
        )
        assert 'Exit status: 23' in out

    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    @pytest.mark.parametrize(
        'multi_setting_update',
        [['remote_execution_cleanup_working_dirs=false', 'remote_execution_remote_working_dir']],
        indirect=True,
    )
    def test_positive_use_alternate_directory(
        self, multi_setting_update, rex_contenthost, module_target_sat
    ):
        """Use alternate working directory on client to execute rex jobs

        :id: a0181f18-d3dc-4bd9-a2a6-430c2a49809e

        :steps:
            1. Create an alternate working directory on the host.
            2. Set the remote_execution_remote_working_dir setting to that directory.
            3. Run a job in push mode against the host.

        :expectedresults: The job succeeds and runs in the alternate working directory

        :customerscenario: true

        :Verifies: SAT-49031

        :parametrized: yes
        """
        client = rex_contenthost
        working_dir = create_remote_working_dir(client)
        working_dir_setting = multi_setting_update[1]
        working_dir_setting.value = working_dir
        working_dir_setting.update({'value'})

        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': 'command=true',
                'search-query': f"name = {client.hostname}",
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)
        assert_job_ran_in_directory(client, working_dir)

    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    @pytest.mark.parametrize(
        'multi_setting_update',
        [['remote_execution_cleanup_working_dirs=false', 'remote_execution_remote_working_dir']],
        indirect=True,
    )
    def test_positive_use_alternate_directory_from_host_parameter(
        self, multi_setting_update, rex_contenthost, module_target_sat
    ):
        """Override the alternate working directory for a single host by using a host parameter

        :id: 8db2729c-4d66-4f2f-9489-cd272f0e7450

        :steps:
            1. Create two alternate working directories on the host.
            2. Set the remote_execution_remote_working_dir setting to the first directory.
            3. Set the remote_execution_remote_working_dir parameter on the host to the second
               directory.
            4. Run a job in push mode against the host.

        :expectedresults: The job succeeds and runs in the directory from the host parameter,
            not in the one from the global setting

        :Verifies: SAT-49031

        :parametrized: yes
        """
        client = rex_contenthost
        global_dir = create_remote_working_dir(client)
        host_dir = create_remote_working_dir(client)
        working_dir_setting = multi_setting_update[1]
        working_dir_setting.value = global_dir
        working_dir_setting.update({'value'})
        module_target_sat.cli.Host.set_parameter(
            {
                'host': client.hostname,
                'name': 'remote_execution_remote_working_dir',
                'value': host_dir,
            }
        )

        command = f'echo {gen_string("alpha")}'
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f'command={command}',
                'search-query': f"name ~ {client.hostname}",
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)
        assert_job_ran_in_directory(client, host_dir)
        assert_job_ran_in_directory(client, global_dir, expected=False)

    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    def test_positive_timeout_to_kill(self, module_org, rex_contenthost, module_target_sat):
        """Use timeout to kill setting to cancel the job

        :id: 580f886b-ac24-4afa-9aca-e9afc5cfdc9c

        :expectedresults: Verify the job was killed after specified times

        :parametrized: yes

        :Verifies: SAT-25243

        :BlockedBy: SAT-36025

        :customerscenario: true
        """
        client = rex_contenthost
        command = r'for run in {1..160}; do sleep 1; done'
        template_id = (
            module_target_sat.api.JobTemplate()
            .search(query={'search': 'name="Run Command - Script Default"'})[0]
            .id
        )
        invocation_command = module_target_sat.api.JobInvocation().run(
            synchronous=False,
            data={
                'job_template_id': template_id,
                'organization': module_org.name,
                'inputs': {
                    'command': command,
                },
                'search_query': f'name = {client.hostname}',
                'targeting_type': 'static_query',
                'execution_timeout_interval': '5',
            },
        )
        sleep(10)
        result = module_target_sat.api.JobInvocation(id=invocation_command['id']).read()
        assert result.failed == 1
        out = module_target_sat.cli.JobInvocation.get_output(
            {
                'id': invocation_command['id'],
                'host': client.hostname,
                'organization-id': module_org.id,
            }
        )
        assert 'Timeout for execution passed, trying to stop the job' in out

    @pytest.mark.no_containers
    @pytest.mark.pit_client
    @pytest.mark.pit_server
    @pytest.mark.parametrize(
        'setting_update',
        [
            'remote_execution_effective_user_method=sudo',
            'remote_execution_effective_user_method=su',
        ],
        ids=["sudo", "su"],
        indirect=True,
    )
    @pytest.mark.parametrize(
        'user_path',
        ['ssh_to_effective', 'root_to_effective', 'ssh_to_root'],
        ids=['ssh_to_effective_user', 'root_to_effective_user', 'ssh_to_root'],
    )
    @pytest.mark.rhel_ver_match(r'^(?!.*fips).*$')
    def test_run_job_effective_user(
        self,
        module_rhel_contenthost,
        module_target_sat,
        setting_update,
        module_org,
        module_ak_with_cv,
        user_path,
    ):
        """Run default job template as effective user on a host, test ssh user as well.

        :id: 0cd75cab-f699-47e6-94d3-4477d2a94bb7

        :BZ: 1451675, 1804685

        :Verifies: SAT-22554, SAT-23229, SAT-39761

        :expectedresults: Verify the job was successfully run under the
            effective user identity on host, make sure the password is
            used

        :parametrized: yes

        :customerscenario: true
        """
        client = module_rhel_contenthost
        client.register(module_org, None, module_ak_with_cv.name, module_target_sat, force=True)

        ssh_username = f"sshuser_{gen_string('alpha')}"
        ssh_password = gen_string('alpha')
        username = f"effuser_{gen_string('alpha')}"
        password = gen_string('cjk')
        filename = gen_string('alpha')

        setup_cmd = (
            f"useradd {ssh_username} -G wheel; echo {ssh_username}:{ssh_password} | chpasswd; "
            f"useradd {username} -G wheel; echo {username}:{password} | chpasswd"
        )
        make_user_job = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f"command={setup_cmd}",
                'search-query': f"name ~ {client.hostname}",
                'description-format': 'adding users',
            }
        )
        assert_job_invocation_result(module_target_sat, make_user_job['id'], client.hostname)
        client.execute('echo "Defaults targetpw" >> /etc/sudoers')

        # Build invocation options and file path per user path
        match user_path:
            case 'ssh_to_effective':
                file_path = f'/home/{username}/{filename}'
                invocation_kwargs = {
                    'ssh-user': ssh_username,
                    'password': ssh_password,
                    'effective-user': username,
                    'effective-user-password': password,
                }
            case 'root_to_effective':
                file_path = f'/home/{username}/{filename}'
                invocation_kwargs = {
                    'ssh-user': 'root',
                    'password': settings.server.ssh_password,
                    'effective-user': username,
                    'effective-user-password': password,
                }
            case _:  # ssh_to_root
                file_path = f'/root/{filename}'
                invocation_kwargs = {
                    'ssh-user': ssh_username,
                    'password': ssh_password,
                    'effective-user': 'root',
                    'effective-user-password': settings.server.ssh_password,
                }

        # SAT-39761, handle the case with no setfacl and no root involved
        setfacl = bool(client.run('which setfacl').stdout.strip())
        if user_path in ('ssh_to_effective') and not setfacl:
            with pytest.raises(CLIFactoryError):
                module_target_sat.cli_factory.job_invocation(
                    {
                        'job-template': 'Run Command - Script Default',
                        'inputs': f'command=touch {file_path}',
                        'search-query': f"name ~ {client.hostname}",
                        **invocation_kwargs,
                    }
                )
            return

        # Positive run: create a file as the effective user
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f'command=touch {file_path}',
                'search-query': f"name ~ {client.hostname}",
                **invocation_kwargs,
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)
        result = client.execute(f"stat -c '%U' {file_path}")
        if user_path != 'ssh_to_root':
            result = client.execute(f"stat -c '%G' {file_path}")
        assert result.stdout.strip('\n') == invocation_kwargs['effective-user'], (
            f"File {file_path} is not owned by {invocation_kwargs['effective-user']}"
        )

        # Negative check: unspecified effective-user-password
        filename2 = gen_string('alpha')
        match user_path:
            case 'ssh_to_root':
                file_path_neg = f'/root/{filename2}'
                neg_kwargs = {
                    'ssh-user': ssh_username,
                    'password': ssh_password,
                    'effective-user': 'root',
                }
            case 'ssh_to_effective':
                file_path_neg = f'/home/{username}/{filename2}'
                neg_kwargs = {
                    'ssh-user': ssh_username,
                    'password': ssh_password,
                    'effective-user': username,
                }
        if user_path in ('ssh_to_effective', 'ssh_to_root'):
            with pytest.raises(CLIFactoryError):
                module_target_sat.cli_factory.job_invocation(
                    {
                        'job-template': 'Run Command - Script Default',
                        'inputs': f'command=touch {file_path_neg}',
                        'search-query': f"name ~ {client.hostname}",
                        **neg_kwargs,
                    }
                )

        # Negative check: effective user privilege (only when effective user is not root)
        if user_path in ('ssh_to_effective', 'root_to_effective'):
            command = 'touch /root/test'
            with pytest.raises(CLIFactoryError) as error:
                module_target_sat.cli_factory.job_invocation(
                    {
                        'job-template': 'Run Command - Script Default',
                        'inputs': f'command={command}',
                        'search-query': f"name ~ {client.hostname}",
                        'ssh-user': ssh_username if user_path == 'ssh_to_effective' else 'root',
                        'password': ssh_password if user_path == 'ssh_to_effective' else '',
                        'effective-user': username,
                        'effective-user-password': password,
                    }
                )
            assert 'A sub task failed' in error.value.args[0]
            task = module_target_sat.cli.Task.list_tasks({'search': command})[0]
            search = module_target_sat.cli.Task.list_tasks({'search': f'id={task["id"]}'})
            assert search[0]['action'] == task['action']
            job_id = [
                job['id']
                for job in module_target_sat.cli.JobInvocation.list()
                if job['description'] == f'Run {command}'
            ][0]
            out = module_target_sat.cli.JobInvocation.get_output(
                {
                    'id': job_id,
                    'host': client.hostname,
                    'organization-id': module_org.id,
                }
            )
            assert 'Permission denied' in out

    @pytest.mark.parametrize(
        'multi_global_param_update',
        [
            [
                'remote_execution_ssh_user',
                'remote_execution_effective_user_method',
            ],
        ],
        ids=["global-param-sudo"],
        indirect=True,
    )
    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    def test_positive_run_job_ssh_user_from_global_param(
        self,
        rex_contenthost,
        module_target_sat,
        multi_global_param_update,
        module_org,
        module_ak_with_cv,
    ):
        """Run default job template with global ssh user, effective user and sudo

        :id: 0adaf5a2-930a-4050-863b-62456234ce8c

        :Verifies: SAT-28443

        :customerscenario: true

        :steps:
            1. set global parameters for rex
            2. re-register the client to check that sudo setup was performed based on parameters
            3. run rex to see that sudo was configured correctly

        :expectedresults: Verify global parameters are used to set up rex during registration

        :parametrized: yes
        """
        client = rex_contenthost

        # configure global settings
        ssh_username = f"sshuser_{gen_string('alpha')}"
        ssh_password = gen_string('alpha')
        username = f"effuser_{gen_string('alpha')}"
        password = gen_string('alpha')
        filename = gen_string('alpha')
        multi_global_param_update[0].value = ssh_username
        multi_global_param_update[1].value = 'sudo'
        for param in multi_global_param_update:
            param.update({'value'})

        # add users to the host
        make_user_job = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f"command=useradd {ssh_username}; echo {ssh_username}:{ssh_password} | chpasswd; useradd {username}; echo {username}:{password} | chpasswd",
                'search-query': f"name ~ {client.hostname}",
                'effective-user': 'root',
                'ssh-user': 'root',
                'description-format': 'adding users',
            }
        )
        assert_job_invocation_result(module_target_sat, make_user_job['id'], client.hostname)

        # re-register host to run the remote_execution_ssh_keys snippet with new defaults
        client.register(module_org, None, module_ak_with_cv.name, module_target_sat, force=True)

        # check the sudoers.d entry was created by the snippet
        result = client.execute(f'''stat -c "%a %n" /etc/sudoers.d/{ssh_username}''')
        assert '440' in result.stdout

        client.execute('echo "Defaults targetpw" >> /etc/sudoers')

        # create a file as new user
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f"command=touch /home/{username}/{filename}",
                'search-query': f"name ~ {client.hostname}",
                'ssh-user': f'{ssh_username}',
                'password': f'{ssh_password}',
                'effective-user': f'{username}',
                'effective-user-password': f'{password}',
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)

        # check the file owner
        result = client.execute(
            f'''stat -c '%U' /home/{username}/{filename}''',
        )
        assert username == result.stdout.strip('\n')

    @pytest.mark.parametrize(
        'multi_setting_update',
        [
            [
                'remote_execution_effective_user',
                'remote_execution_effective_user_password',
                'remote_execution_effective_user_method',
                'remote_execution_ssh_user',
                'remote_execution_ssh_password',
            ],
        ],
        ids=["settings"],
        indirect=True,
    )
    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    def test_positive_run_job_effective_user_from_settings(
        self,
        rex_contenthost,
        module_target_sat,
        multi_setting_update,
        module_org,
        module_ak_with_cv,
    ):
        """Run default job template with ssh user, effective user and method defined in settings

        :id: 689e20c3-558a-47dc-a4dc-c067d1fb33fe

        :expectedresults: Verify the job uses default values from settings

        :BlockedBy: SAT-30443

        :steps:
            1. set global settings
            2. create users on a client via rex overriding the global setinggs
            3. run another rex checking that global settings are used

        :parametrized: yes
        """
        client = rex_contenthost

        # configure global settings
        ssh_username = f"sshuser_{gen_string('alpha')}"
        ssh_password = gen_string('alpha')
        username = f"effuser_{gen_string('alpha')}"
        password = gen_string('alpha')
        filename = gen_string('alpha')
        multi_setting_update[0].value = username
        multi_setting_update[1].value = password
        multi_setting_update[2].value = 'sudo'
        multi_setting_update[3].value = ssh_username
        multi_setting_update[4].value = ssh_password
        for param in multi_setting_update:
            param.update({'value'})

        # add users to the host
        make_user_job = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f"command=useradd {ssh_username} -G wheel; echo {ssh_username}:{ssh_password} | chpasswd; useradd {username}; echo {username}:{password} | chpasswd",
                'search-query': f"name ~ {client.hostname}",
                'effective-user': 'root',
                'ssh-user': 'root',
                'description-format': 'adding users',
                'password': '',
                'effective-user-password': '',
            }
        )
        assert_job_invocation_result(module_target_sat, make_user_job['id'], client.hostname)
        client.execute('echo "Defaults targetpw" >> /etc/sudoers')

        # create a file using global ssh-user and effective-user settings
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f"command=touch /home/{username}/{filename}",
                'search-query': f"name ~ {client.hostname}",
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)

        # check the file owner
        result = client.execute(
            f'''stat -c '%U' /home/{username}/{filename}''',
        )
        # assert the file is owned by the effective user
        assert username == result.stdout.strip('\n')
        result = client.execute(
            f'''stat -c '%G' /home/{username}/{filename}''',
        )
        # assert the file is in the effective user's group
        assert username == result.stdout.strip('\n')

    @pytest.mark.e2e
    @pytest.mark.rhel_ver_match('[^6].*')
    def test_positive_run_custom_job_template(self, rex_contenthost, module_org, target_sat):
        """Run custom template on host connected

        :id: 9740eb1d-59f5-42b2-b3ab-659ca0202c74

        :expectedresults: Verify the job was successfully ran against the host

        :bz: 1872688, 1811166

        :customerscenario: true

        :CaseImportance: Critical

        :parametrized: yes
        """
        self.org = module_org
        client = rex_contenthost
        template_file = 'template_file.txt'
        target_sat.execute(f'echo "echo Enforcing" > {template_file}')
        template_name = gen_string('alpha', 7)
        target_sat.cli_factory.job_template(
            {'organizations': self.org.name, 'name': template_name, 'file': template_file}
        )
        invocation_command = target_sat.cli_factory.job_invocation(
            {'job-template': template_name, 'search-query': f'name ~ {client.hostname}'}
        )
        assert_job_invocation_result(target_sat, invocation_command['id'], client.hostname)

    @pytest.mark.upgrade
    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    def test_positive_run_default_job_template_multiple_hosts(
        self, rex_contenthosts, module_target_sat
    ):
        """Run default job template against multiple hosts

        :id: 694a21d3-243b-4296-8bd0-4bad9663af15

        :expectedresults: Verify the job was successfully ran against all hosts

        :parametrized: yes
        """
        clients = rex_contenthosts
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': 'command=ls',
                'search-query': f'name ~ {clients[0].hostname} or name ~ {clients[1].hostname}',
            }
        )
        # collect output messages from clients
        output_msgs = []
        for vm in clients:
            output_msgs.append(
                'host output from {}: {}'.format(
                    vm.hostname,
                    ' '.join(
                        module_target_sat.cli.JobInvocation.get_output(
                            {'id': invocation_command['id'], 'host': vm.hostname}
                        )
                    ),
                )
            )
        result = module_target_sat.cli.JobInvocation.info({'id': invocation_command['id']})
        assert result['success'] == '2', output_msgs

    @pytest.mark.no_containers
    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    @pytest.mark.skipif(
        (not settings.robottelo.repos_hosting_url), reason='Missing repos_hosting_url'
    )
    def test_positive_install_remove_multiple_packages_with_a_job(
        self, rhel_contenthost, module_org, module_ak_with_cv, target_sat
    ):
        """Run job to install and remove several packages on host

        :id: 8b73033f-83c9-4024-83c3-5e442a79d320

        :expectedresults: Verify the packages were successfully installed
            and removed on a host

        :parametrized: yes
        """
        client = rhel_contenthost
        packages = ['monkey', 'panda', 'seal']
        client.register(
            module_org,
            None,
            module_ak_with_cv.name,
            target_sat,
            repo_data=f'repo={settings.repos.yum_3.url}',
        )
        # Install packages
        invocation_command = target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Install Package - Katello Script Default',
                'inputs': f'package={" ".join(packages)}',
                'search-query': f'name ~ {client.hostname}',
            }
        )
        assert_job_invocation_result(target_sat, invocation_command['id'], client.hostname)
        result = client.run(f'rpm -q {" ".join(packages)}')
        assert result.status == 0
        # Update packages
        pre_versions = result.stdout.splitlines()
        result = client.run(f'dnf -y downgrade {" ".join(packages)}')
        assert result.status == 0
        invocation_command = target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Update Package - Katello Script Default',
                'inputs': f'package={" ".join(packages)}',
                'search-query': f'name ~ {client.hostname}',
            }
        )
        assert_job_invocation_result(target_sat, invocation_command['id'], client.hostname)
        post_versions = client.run(f'rpm -q {" ".join(packages)}').stdout.splitlines()
        assert set(pre_versions) == set(post_versions)
        # Remove packages
        invocation_command = target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Remove Package - Katello Script Default',
                'inputs': f'package={" ".join(packages)}',
                'search-query': f'name ~ {client.hostname}',
            }
        )
        assert_job_invocation_result(target_sat, invocation_command['id'], client.hostname)
        result = client.run(f'rpm -q {" ".join(packages)}')
        assert result.status == len(packages)

    @pytest.mark.no_containers
    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    @pytest.mark.skipif(
        (not settings.robottelo.repos_hosting_url), reason='Missing repos_hosting_url'
    )
    def test_positive_install_remove_packagegroup_with_a_job(
        self, rhel_contenthost, module_org, module_ak_with_cv, target_sat
    ):
        """Run job to install and remove several package groups on host

        :id: 5be2a5c0-199a-4655-9784-e95c7ef151f5

        :expectedresults: Verify the package groups were successfully installed
            and removed on a host

        :parametrized: yes
        """
        client = rhel_contenthost
        groups = ['birds', 'mammals']
        client.register(
            module_org,
            None,
            module_ak_with_cv.name,
            target_sat,
            repo_data=f'repo={settings.repos.yum_1.url}',
        )
        # Install the package groups
        invocation_command = target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Install Group - Katello Script Default',
                'inputs': f'package={" ".join(groups)}',
                'search-query': f'name ~ {client.hostname}',
            }
        )
        assert_job_invocation_result(target_sat, invocation_command['id'], client.hostname)
        result = client.run('dnf grouplist --installed')
        assert all(item in result.stdout for item in groups)
        # Remove one of the installed package groups
        remove = random.choice(groups)
        invocation_command = target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Remove Group - Katello Script Default',
                'inputs': f'package={remove}',
                'search-query': f'name ~ {client.hostname}',
            }
        )
        assert_job_invocation_result(target_sat, invocation_command['id'], client.hostname)
        result = client.run('dnf grouplist --installed')
        assert remove not in result.stdout

    @pytest.mark.no_containers
    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    @pytest.mark.skipif(
        (not settings.robottelo.repos_hosting_url), reason='Missing repos_hosting_url'
    )
    def test_positive_install_errata_with_a_job(
        self, rhel_contenthost, module_org, module_ak_with_cv, target_sat
    ):
        """Run job to install errata on host

        :id: d906a884-9fd7-48dc-a91b-fa6e8c3311c1

        :expectedresults: Verify the errata was successfully installed on a host

        :parametrized: yes
        """
        client = rhel_contenthost
        client.register(
            module_org,
            None,
            module_ak_with_cv.name,
            target_sat,
            repo_data=f'repo={settings.repos.yum_1.url}',
        )
        client.run(f'dnf install -y {constants.FAKE_1_CUSTOM_PACKAGE}')
        # Install errata
        invocation_command = target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Install Errata - Katello Script Default',
                'inputs': f'errata={settings.repos.yum_0.errata[1]}',
                'search-query': f'name ~ {client.hostname}',
            }
        )
        assert_job_invocation_result(target_sat, invocation_command['id'], client.hostname)
        result = client.run(f'rpm -q {constants.FAKE_2_CUSTOM_PACKAGE}')
        assert result.status == 0

    @pytest.mark.parametrize('feature', **parametrized(valid_feature_names()))
    def test_positive_match_feature_templates(self, target_sat, feature):
        """Verify the `feature` names match the correct templates

        :id: a7cf23fe-4d3b-4bd2-b921-d31ad3e4d7e9

        :expectedresults: All features exist and match the expected templates

        :parametrized: yes
        """
        result = target_sat.cli.RemoteExecutionFeature.info({'id': feature['label']})
        assert result['job-template-name'] == feature['jt_name']

    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    def test_positive_run_recurring_job_with_max_iterations(self, rex_contenthost, target_sat):
        """Run default job template multiple times with max iteration

        :id: 0a3d1627-95d9-42ab-9478-a908f2a7c509

        :expectedresults: Verify the job was run not more than the specified
            number of times.

        :parametrized: yes
        """
        client = rex_contenthost
        invocation_command = target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': 'command=ls',
                'search-query': f"name ~ {client.hostname}",
                'cron-line': '* * * * *',  # every minute
                'max-iteration': 2,  # just two runs
            }
        )
        result = target_sat.cli.JobInvocation.info({'id': invocation_command['id']})
        assert_job_invocation_status(
            target_sat, invocation_command['id'], client.hostname, 'queued'
        )
        sleep(150)
        rec_logic = target_sat.cli.RecurringLogic.info({'id': result['recurring-logic-id']})
        assert rec_logic['state'] == 'finished'
        assert rec_logic['iteration'] == '2'

    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    def test_positive_time_expressions(self, rex_contenthost, target_sat):
        """Test various expressions for extended cronline syntax

        :id: 584e7b27-9484-436a-b850-11acb900a7d8

        :expectedresults: Verify the job was scheduled to the expected
            iteration

        :bz: 1967030

        :customerscenario: true

        """
        client = rex_contenthost
        # cronline uses https://github.com/floraison/fugit; the expected
        # values are computed from the time each invocation is created so
        # they cannot go stale when a cron boundary is crossed mid-test
        fugit_expressions = [
            ['@yearly', lambda now: f'{now.year + 1}/01/01 00:00:00'],
            ['@monthly', lambda now: f'{(now + relativedelta(months=1)):%Y/%m}/01 00:00:00'],
            ['@weekly', next_sunday_midnight],
            ['@midnight', lambda now: f'{(now + timedelta(days=1)):%Y/%m/%d} 00:00:00'],
            ['@hourly', lambda now: f'{(now + timedelta(hours=1)):%Y/%m/%d %H}:00:00'],
            # last day of month
            ['0 0 last * *', lambda now: next_monthly_occurrence(now, last_day_of_month, 0)],
            # last friday of month at 7
            ['0 7 * * fri#-1', lambda now: next_monthly_occurrence(now, last_friday_of_month, 7)],
        ]
        for exp in fugit_expressions:
            invocation_command = target_sat.cli_factory.job_invocation(
                {
                    'job-template': 'Run Command - Script Default',
                    'inputs': 'command=ls',
                    'search-query': f"name ~ {client.hostname}",
                    'cron-line': exp[0],
                    'max-iteration': 1,
                }
            )
            now = datetime.now(UTC).replace(tzinfo=None)
            expected_occurrence = exp[1](now)
            result = target_sat.cli.JobInvocation.info({'id': invocation_command['id']})
            assert_job_invocation_status(
                target_sat, invocation_command['id'], client.hostname, 'queued'
            )
            rec_logic = target_sat.cli.RecurringLogic.info({'id': result['recurring-logic-id']})
            assert rec_logic['next-occurrence'] == expected_occurrence, (
                f'Job was not scheduled as expected using {exp[0]}'
            )

    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    def test_positive_run_scheduled_job_template(self, rex_contenthost, target_sat):
        """Schedule a job to be run against a host

        :id: 0407e3de-ef59-4706-ae0d-b81172b81e5c

        :expectedresults: Verify the job was successfully ran after the
            designated time


        :parametrized: yes
        """
        client = rex_contenthost
        system_current_time = target_sat.execute('date --utc +"%b %d %Y %I:%M%p"').stdout
        current_time_object = datetime.strptime(system_current_time.strip('\n'), '%b %d %Y %I:%M%p')
        plan_time = (current_time_object + timedelta(seconds=60)).strftime("%Y-%m-%d %H:%M UTC")
        invocation_command = target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': 'command=ls',
                'start-at': plan_time,
                'search-query': f"name ~ {client.hostname}",
            }
        )
        # Wait until the job runs
        target_sat.wait_for_tasks(
            f'resource_type = JobInvocation and resource_id = {invocation_command["id"]}',
            search_rate=10,
        )

    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    def test_negative_schedule_job_template(self, target_sat):
        """Try to schedule a job in the past

        :id: e691d3bc-9de4-11f0-842b-183d2dca5728

        :expectedresults: the job is not scheduled

        :verifies: SAT-28485

        :customerscenario: true

        :parametrized: yes
        """
        with pytest.raises(CLIFactoryError) as err:
            target_sat.cli_factory.job_invocation(
                {
                    'job-template': 'Run Command - Script Default',
                    'inputs': 'command=ls',
                    'start-at': (datetime.now(UTC) - timedelta(seconds=60)).strftime(
                        f"%Y-%m-%d %H:%M {UTC}"
                    ),
                    'search-query': f"name ~ {target_sat.hostname}",
                }
            )
        assert 'Triggering: Start at is in the past' in str(err.value), 'Error message not found'
        assert 'status 70' in str(err.value), 'Unexpected status code'

    @pytest.mark.rhel_ver_list([8, 9])
    def test_recurring_with_unreachable_host(self, module_target_sat, rhel_contenthost):
        """Run a recurring task against a host that is not reachable and verify it gets rescheduled

        :id: 570f6d75-6bbf-40b0-a1df-6c26b588dca8

        :expectedresults: The job is being rescheduled indefinitely even though it fails

        :BZ: 1784254

        :customerscenario: true

        :parametrized: yes
        """
        cli = module_target_sat.cli
        host = module_target_sat.cli_factory.make_fake_host()
        # shutdown the host and wait for it to surely be unreachable
        rhel_contenthost.execute("shutdown -h +1")  # shutdown after one minute
        sleep(120)
        invocation = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': 'command=echo this would never run',
                'search-query': f'name ~ {host.name}',
                'cron-line': '* * * * *',  # every minute
            }
        )
        cli.RecurringLogic.info(
            {'id': cli.JobInvocation.info({'id': invocation.id})['recurring-logic-id']}
        )
        # wait for the third task to be planned which verifies the BZ
        wait_for(
            lambda: (
                int(
                    cli.RecurringLogic.info(
                        {'id': cli.JobInvocation.info({'id': invocation.id})['recurring-logic-id']}
                    )['task-count']
                )
                > 2
            ),
            timeout=180,
            delay=10,
        )
        # check that the first task indeed failed which verifies the test was done correctly
        assert cli.JobInvocation.info({'id': invocation.id})['failed'] != '0'


class TestRexUsers:
    """Tests related to remote execution users"""

    @pytest.fixture(scope='class')
    def class_rexmanager_user(self, module_org, default_location, class_target_sat):
        """Creates a user with Remote Execution Manager role"""
        password = gen_string('alpha')
        rexmanager = gen_string('alpha')
        class_target_sat.cli_factory.user(
            {
                'login': rexmanager,
                'password': password,
                'organization-ids': module_org.id,
                'location-ids': default_location.id,
            }
        )
        class_target_sat.cli.User.add_role(
            {'login': rexmanager, 'role': 'Remote Execution Manager'}
        )
        return (rexmanager, password)

    @pytest.fixture(scope='class')
    def class_rexinfra_user(self, module_org, default_location, class_target_sat):
        """Creates a user with all Remote Execution related permissions"""
        password = gen_string('alpha')
        rexinfra = gen_string('alpha')
        class_target_sat.cli_factory.user(
            {
                'login': rexinfra,
                'password': password,
                'organization-ids': module_org.id,
                'location-ids': default_location.id,
            }
        )
        role = class_target_sat.cli_factory.make_role({'organization-ids': module_org.id})
        invocation_permissions = [
            permission['name']
            for permission in class_target_sat.cli.Filter.available_permissions(
                {'search': 'resource_type=JobInvocation'}
            )
        ]
        template_permissions = [
            permission['name']
            for permission in class_target_sat.cli.Filter.available_permissions(
                {'search': 'resource_type=JobTemplate'}
            )
        ]
        permissions = ','.join(invocation_permissions)
        class_target_sat.cli_factory.make_filter(
            {'role-id': role['id'], 'permissions': permissions}
        )
        permissions = ','.join(template_permissions)
        # needs execute_jobs_on_infrastructure_host permission
        class_target_sat.cli_factory.make_filter(
            {'role-id': role['id'], 'permissions': permissions}
        )
        class_target_sat.cli.User.add_role({'login': rexinfra, 'role': role['name']})
        class_target_sat.cli.User.add_role({'login': rexinfra, 'role': 'Remote Execution Manager'})
        return (rexinfra, password)

    @pytest.mark.upgrade
    @pytest.mark.parametrize(
        'infra_host',
        ['target_sat', 'module_capsule_configured'],
        ids=['satellite', 'capsule'],
        indirect=True,
    )
    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    @pytest.mark.no_containers
    def test_positive_rex_against_infra_hosts(
        self,
        rex_contenthost,
        class_rexmanager_user,
        class_rexinfra_user,
        default_location,
        target_sat,
        infra_host,
        module_org,
    ):
        """
        Tests related to remote execution against Satellite host

        :id: 36942e30-b885-4ba3-933b-7f59888935c9

        :steps:
            1. Run rex job against Satellite and Capsule as admin
            2. Run rex job against Satellite and Capsule as a REX admin
            3. Run rex job against Satellite and Capsule as a custom user with
               required permission

        :expectedresults: Only users with execute_jobs_on_infrastructure_host perm
            can run rex against Satellite

        :BlockedBy: SAT-52557

        :caseautomation: Automated

        :parametrized: yes

        """
        client = rex_contenthost
        infra_host.add_rex_key(satellite=target_sat)
        target_sat.cli.Host.update(
            {'name': infra_host.hostname, 'new-organization-id': module_org.id}
        )
        target_sat.cli.Host.update(
            {'name': infra_host.hostname, 'new-location-id': default_location.id}
        )

        # run job as admin
        command = f"echo {gen_string('alpha')}"
        invocation_command = target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f'command={command}',
                'search-query': f"name ^ ({client.hostname}, {infra_host.hostname})",
            }
        )
        output_msgs = []
        hostnames = [client.hostname, infra_host.hostname]
        for hostname in hostnames:
            inv_output = ' '.join(
                target_sat.cli.JobInvocation.get_output(
                    {'id': invocation_command['id'], 'host': hostname}
                )
            )
            output_msgs.append(f"host output from {hostname}: {inv_output}")
        result = target_sat.cli.JobInvocation.info({'id': invocation_command['id']})
        assert result['success'] == '2', output_msgs

        # run job as regular rex user on all hosts
        invocation_command = target_sat.cli_factory.job_invocation_with_credentials(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f'command={command}',
                'search-query': f"name ^ ({client.hostname}, {infra_host.hostname})",
            },
            class_rexmanager_user,
        )

        result = target_sat.cli.JobInvocation.info({'id': invocation_command['id']})
        assert result['success'] == '1'

        # run job as regular rex user just on infra hosts
        invocation_command = target_sat.cli_factory.job_invocation_with_credentials(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f'command={command}',
                'search-query': f"name ^ ({infra_host.hostname})",
            },
            class_rexmanager_user,
        )
        result = target_sat.cli.JobInvocation.info({'id': invocation_command['id']})
        assert result['success'] == '0'

        # run job as rex user on Satellite
        invocation_command = target_sat.cli_factory.job_invocation_with_credentials(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f'command={command}',
                'search-query': f"name ^ ({infra_host.hostname})",
            },
            class_rexinfra_user,
        )
        result = target_sat.cli.JobInvocation.info({'id': invocation_command['id']})
        assert result['success'] == '1'


class TestPullProviderRex:
    """Tests related to remote execution via pull provider (mqtt)"""

    @pytest.mark.upgrade
    @pytest.mark.no_containers
    @pytest.mark.client_release
    @pytest.mark.parametrize(
        'setting_update',
        ['remote_execution_global_proxy=False'],
        ids=["no_global_proxy"],
        indirect=True,
    )
    @pytest.mark.rhel_ver_match('[^10].*')
    def test_positive_run_job_on_host_converted_to_pull_provider(
        self,
        module_org,
        smart_proxy_location,
        module_ak_with_cv,
        module_target_sat,
        module_capsule_configured_mqtt,
        rhel_contenthost_with_repos,
        setting_update,
    ):
        """Run custom template on host converted to mqtt

        :id: 9ad68172-de7b-4578-a3ae-49b6ff461691

        :expectedresults: Verify the job was successfully ran against the host converted to mqtt

        :BlockedBy: SAT-40479

        :CaseImportance: Critical

        :parametrized: yes
        """
        client = rhel_contenthost_with_repos
        client_repo = ohsnap.dogfood_repository(
            settings.ohsnap,
            product='client',
            repo='client',
            release='client',
            os_release=client.os_version.major,
        )
        # Update module_capsule_configured_mqtt to include module_org/smart_proxy_location
        module_target_sat.cli.Capsule.update(
            {
                'name': module_capsule_configured_mqtt.hostname,
                'organization-ids': module_org.id,
                'location-ids': smart_proxy_location.id,
            }
        )
        ensure_capsule_has_lifecycle_environment(module_capsule_configured_mqtt, module_ak_with_cv)
        # register host with rex, enable client repo, install katello-agent
        result = client.register(
            module_org,
            smart_proxy_location,
            module_ak_with_cv.name,
            module_capsule_configured_mqtt,
            packages=['katello-agent'],
            repo_data=f'repo={client_repo.baseurl}',
            ignore_subman_errors=True,
            force=True,
        )
        assert result.status == 0, f'Failed to register host: {result.stderr}'

        service_name = client.get_yggdrasil_service_name()
        # install conversion script (SAT-1670)
        result = client.execute('yum install -y katello-pull-transport-migrate')
        assert result.status == 0, 'Failed to install katello-pull-transport-migrate'
        # check mqtt client is running
        result = client.execute(f'systemctl status {service_name}')
        assert result.status == 0, f'Failed to start yggdrasil on client: {result.stderr}'
        # run script provider rex command
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': 'command=ls',
                'search-query': f"name ~ {client.hostname}",
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)
        # run Ansible rex command to prove ssh provider works, remove katello-agent
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Remove Package - Katello Script Default',
                'inputs': 'package=katello-agent',
                'search-query': f"name ~ {client.hostname}",
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)

        # check katello-agent removal did not influence ygdrassil (SAT-1672)
        result = client.execute(f'systemctl status {service_name}')
        assert result.status == 0, f'Failed to start yggdrasil on client: {result.stderr}'
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': 'command=ls',
                'search-query': f"name ~ {client.hostname}",
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)
        result = module_target_sat.cli.JobInvocation.info({'id': invocation_command['id']})

    @pytest.mark.no_containers
    @pytest.mark.parametrize(
        'setting_update',
        ['remote_execution_global_proxy=False'],
        ids=["no_global_proxy"],
        indirect=True,
    )
    def test_positive_run_job_in_chosen_directory(
        self,
        module_org,
        module_target_sat,
        smart_proxy_location,
        module_ak_with_cv,
        module_capsule_configured_mqtt,
        rhel_contenthost_with_repos,
        setting_update,
    ):
        """Run job on host registered to mqtt, check it honors run directory

        :id: d4ae37db-d3b6-41b3-bd98-48c29389e4c5

        :expectedresults: Verify the job was successfully ran against the host registered to mqtt, in the correct directory

        :BlockedBy: SAT-40479

        :BZ: 2217079

        :parametrized: yes
        """
        client = rhel_contenthost_with_repos
        client_repo = ohsnap.dogfood_repository(
            settings.ohsnap,
            product='client',
            repo='client',
            release='client',
            os_release=client.os_version.major,
        )
        # Update module_capsule_configured_mqtt to include module_org/smart_proxy_location
        module_target_sat.cli.Capsule.update(
            {
                'name': module_capsule_configured_mqtt.hostname,
                'organization-ids': module_org.id,
                'location-ids': smart_proxy_location.id,
            }
        )
        ensure_capsule_has_lifecycle_environment(module_capsule_configured_mqtt, module_ak_with_cv)
        # register host with pull provider rex
        result = client.register(
            module_org,
            smart_proxy_location,
            module_ak_with_cv.name,
            module_capsule_configured_mqtt,
            setup_remote_execution_pull=True,
            repo_data=f'repo={client_repo.baseurl}',
            ignore_subman_errors=True,
            force=True,
        )
        assert result.status == 0, f'Failed to register host: {result.stderr}'

        # check mqtt client is running
        service_name = client.get_yggdrasil_service_name()
        result = client.execute(f'systemctl status {service_name}')
        assert result.status == 0, f'Failed to start yggdrasil on client: {result.stderr}'

        # yggdrasil 0.4+ uses a separate service for configuration
        worker_service = (
            service_name
            if service_name == "yggdrasild"
            else "com.redhat.Yggdrasil1.Worker1.foreman"
        )

        # create a new directory and set in in yggdrasil
        path = f'/{gen_string("alpha")}'
        config_path_dir = f'/etc/systemd/system/{worker_service}.service.d/'
        config_path = f'{config_path_dir}/override.conf'
        assert (
            client.execute(
                f'mkdir {path} && mount -t tmpfs tmpfs {path} && mkdir {config_path_dir} && echo -e "[Service]\nEnvironment=FOREMAN_YGG_WORKER_WORKDIR={path}" > {config_path} && systemctl daemon-reload && systemctl restart {worker_service}'
            ).status
            == 0
        )

        # run rex command in the created directory
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': 'command=printenv',
                'search-query': f"name ~ {client.hostname}",
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)
        assert (
            f'FOREMAN_YGG_WORKER_WORKDIR={path}'
            in module_target_sat.cli.JobInvocation.get_output(
                {'id': invocation_command['id'], 'host': client.hostname}
            )
        )

        # remount the directory as noexec
        client.execute(f'mount -o remount,noexec {path}')

        # run rex command in the created directory again;
        # it should fail; if it does not, it is probably not being run in that directory
        with pytest.raises(CLIFactoryError):
            invocation_command = module_target_sat.cli_factory.job_invocation(
                {
                    'job-template': 'Run Command - Script Default',
                    'inputs': 'command=printenv',
                    'search-query': f"name ~ {client.hostname}",
                }
            )

    @pytest.mark.upgrade
    @pytest.mark.e2e
    @pytest.mark.pit_client
    @pytest.mark.no_containers
    @pytest.mark.client_release
    @pytest.mark.parametrize(
        'setting_update',
        ['remote_execution_global_proxy=False'],
        ids=["no_global_proxy"],
        indirect=True,
    )
    def test_positive_run_job_on_host_registered_to_pull_provider(
        self,
        module_org,
        module_target_sat,
        smart_proxy_location,
        module_ak_with_cv,
        module_capsule_configured_mqtt,
        rhel_contenthost_with_repos,
        setting_update,
    ):
        """Run custom template on host registered to mqtt, check effective user setting

        :id: 759ad51d-eea7-4d7b-b6ee-60af2b814464

        :expectedresults: Verify the job was successfully ran against the host registered to mqtt,
            effective user setting is honored.

        :BlockedBy: SAT-40479

        :CaseImportance: Critical

        :Verifies: SAT-30141

        :parametrized: yes
        """
        client = rhel_contenthost_with_repos
        client_repo = ohsnap.dogfood_repository(
            settings.ohsnap,
            product='client',
            repo='client',
            release='client',
            os_release=client.os_version.major,
        )
        # Update module_capsule_configured_mqtt to include module_org/smart_proxy_location
        module_target_sat.cli.Capsule.update(
            {
                'name': module_capsule_configured_mqtt.hostname,
                'organization-ids': module_org.id,
                'location-ids': smart_proxy_location.id,
            }
        )
        ensure_capsule_has_lifecycle_environment(module_capsule_configured_mqtt, module_ak_with_cv)
        # register host with pull provider rex (SAT-1677)
        result = client.register(
            module_org,
            smart_proxy_location,
            module_ak_with_cv.name,
            module_capsule_configured_mqtt,
            setup_remote_execution_pull=True,
            repo_data=f'repo={client_repo.baseurl}',
            ignore_subman_errors=True,
            force=True,
        )

        assert result.status == 0, f'Failed to register host: {result.stderr}'
        # check mqtt client is running
        service_name = client.get_yggdrasil_service_name()
        result = client.execute(f'systemctl status {service_name}')
        assert result.status == 0, f'Failed to start yggdrasil on client: {result.stderr}'
        # run script provider rex command
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Service Action - Script Default',
                'inputs': f'action=status, service={service_name}',
                'search-query': f"name ~ {client.hostname}",
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)
        # create user on host
        username = gen_string('alpha')
        filename = gen_string('alpha')
        make_user_job = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f"command=useradd -m {username}",
                'search-query': f"name ~ {client.hostname}",
            }
        )
        assert_job_invocation_result(module_target_sat, make_user_job['id'], client.hostname)
        # create a file as new user
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': f"command=touch /home/{username}/{filename}",
                'search-query': f"name ~ {client.hostname}",
                'effective-user': f'{username}',
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)
        # check the file owner
        result = client.execute(
            f'''stat -c '%U' /home/{username}/{filename}''',
        )
        # assert the file is owned by the effective user
        assert username == result.stdout.strip('\n')

        # negative check for effective user privilege on client
        command = 'touch /root/test'
        with pytest.raises(CLIFactoryError) as error:
            invocation_command = module_target_sat.cli_factory.job_invocation(
                {
                    'job-template': 'Run Command - Script Default',
                    'inputs': f"command={command}",
                    'search-query': f"name ~ {client.hostname}",
                    'effective-user': f'{username}',
                }
            )
        assert 'A sub task failed' in error.value.args[0]
        task = module_target_sat.cli.Task.list_tasks({'search': command})[0]
        search = module_target_sat.cli.Task.list_tasks({'search': f'id={task["id"]}'})
        assert search[0]['action'] == task['action']
        job_id = [
            job['id']
            for job in module_target_sat.cli.JobInvocation.list()
            if job['description'] == f'Run {command}'
        ][0]
        out = module_target_sat.cli.JobInvocation.get_output(
            {
                'id': job_id,
                'host': client.hostname,
                'organization-id': module_org.id,
            }
        )
        assert 'Permission denied' in out

    @pytest.mark.upgrade
    @pytest.mark.no_containers
    def test_positive_run_pull_job_on_offline_host(
        self,
        module_org,
        module_target_sat,
        smart_proxy_location,
        module_ak_with_cv,
        module_capsule_configured_mqtt,
        rhel_contenthost_with_repos,
    ):
        """Run pull-mqtt job against offline host

        :id: c4914b78-6414-4a13-87b1-5b5cf01702a0

        :expectedresults: Job is resumed when host comes back online

        :BlockedBy: SAT-40479

        :CaseImportance: Critical

        :parametrized: yes
        """
        client = rhel_contenthost_with_repos
        client_repo = ohsnap.dogfood_repository(
            settings.ohsnap,
            product='client',
            repo='client',
            release='client',
            os_release=client.os_version.major,
        )
        # Update module_capsule_configured_mqtt to include module_org/smart_proxy_location
        module_target_sat.cli.Capsule.update(
            {
                'name': module_capsule_configured_mqtt.hostname,
                'organization-ids': module_org.id,
                'location-ids': smart_proxy_location.id,
            }
        )
        ensure_capsule_has_lifecycle_environment(module_capsule_configured_mqtt, module_ak_with_cv)
        result = client.register(
            module_org,
            smart_proxy_location,
            module_ak_with_cv.name,
            module_capsule_configured_mqtt,
            setup_remote_execution_pull=True,
            repo_data=f'repo={client_repo.baseurl}',
            ignore_subman_errors=True,
            force=True,
        )

        assert result.status == 0, f'Failed to register host: {result.stderr}'
        # check mqtt client is running
        service_name = client.get_yggdrasil_service_name()
        result = client.execute(f'systemctl status {service_name}')
        assert result.status == 0, f'Failed to start yggdrasil on client: {result.stderr}'
        # stop the client on host
        result = client.execute(f'systemctl stop {service_name}')
        assert result.status == 0, f'Failed to stop yggdrasil on client: {result.stderr}'
        # run script provider rex command
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'job-template': 'Run Command - Script Default',
                'inputs': 'command=ls',
                'search-query': f'name ~ {client.hostname}',
                'async': True,
            }
        )
        # assert the job is waiting to be picked up by client
        assert_job_invocation_status(
            module_target_sat, invocation_command['id'], client.hostname, 'running'
        )
        # start client on host
        result = client.execute(f'systemctl start {service_name}')
        assert result.status == 0, f'Failed to start yggdrasil on client: {result.stderr}'
        # wait twice the mqtt_resend_interval (set in module_capsule_configured_mqtt)
        sleep(60)
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)

    @pytest.mark.e2e
    @pytest.mark.no_containers
    @pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
    @pytest.mark.parametrize(
        'setting_update',
        ['remote_execution_global_proxy=False'],
        ids=["no_global_proxy"],
        indirect=True,
    )
    def test_positive_apply_errata_on_pull_provider_host(
        self,
        module_org,
        module_target_sat,
        smart_proxy_location,
        module_ak_with_cv,
        module_capsule_configured_mqtt,
        rhel_contenthost_with_repos,
        setting_update,
    ):
        """Apply errata on host registered to mqtt

        :id: 8c644404-4a26-4e18-ac59-138fd53ffc44

        :expectedresults: Verify that errata were successfully applied on host registered to mqtt

        :BlockedBy: SAT-40479

        :CaseImportance: Critical

        :BZ: 2115767

        :customerscenario: true

        :parametrized: yes
        """
        client = rhel_contenthost_with_repos
        client_repo = ohsnap.dogfood_repository(
            settings.ohsnap,
            product='client',
            repo='client',
            release='client',
            os_release=client.os_version.major,
        )
        # Update module_capsule_configured_mqtt to include module_org/smart_proxy_location
        module_target_sat.cli.Capsule.update(
            {
                'name': module_capsule_configured_mqtt.hostname,
                'organization-ids': module_org.id,
                'location-ids': smart_proxy_location.id,
            }
        )
        ensure_capsule_has_lifecycle_environment(module_capsule_configured_mqtt, module_ak_with_cv)
        # register host with pull provider rex (SAT-1677)
        result = client.register(
            module_org,
            smart_proxy_location,
            module_ak_with_cv.name,
            module_capsule_configured_mqtt,
            setup_remote_execution_pull=True,
            repo_data=f'repo={client_repo.baseurl}',
            ignore_subman_errors=True,
            force=True,
        )

        assert result.status == 0, f'Failed to register host: {result.stderr}'
        # check mqtt client is running
        service_name = client.get_yggdrasil_service_name()
        result = client.execute(f'systemctl status {service_name}')
        assert result.status == 0, f'Failed to start yggdrasil on client: {result.stderr}'

        # enable repo, install old pkg
        client.execute(f'yum-config-manager --add-repo {settings.repos.yum_6.url}')
        client.execute(f'yum install {FAKE_4_CUSTOM_PACKAGE} -y')
        # run script provider rex command to apply errata
        invocation_command = module_target_sat.cli_factory.job_invocation(
            {
                'feature': 'katello_errata_install',
                'search-query': f"name ~ {client.hostname}",
                'inputs': f'errata={settings.repos.yum_6.errata[0]}',
                'organization-id': f'{module_org.id}',
            }
        )
        assert_job_invocation_result(module_target_sat, invocation_command['id'], client.hostname)
