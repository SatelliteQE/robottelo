import contextlib
from functools import lru_cache
import json
import os
from pathlib import PurePath
import random
import re
import shlex
from urllib.parse import urljoin
from urllib.request import urlopen

from broker.helpers import FileLock
from broker.hosts import Host
from fauxfactory import gen_string
from packaging.version import Version
import requests
from wait_for import TimedOutError, wait_for
import yaml

from robottelo import constants
from robottelo.cli.proxy import CapsuleTunnelError
from robottelo.config import robottelo_tmp_dir, settings
from robottelo.constants import (
    FAM_ROOT_DIR,
    PULP_EXPORT_DIR,
    PULP_IMPORT_DIR,
    PUPPET_COMMON_INSTALLER_OPTS,
    PUPPET_SATELLITE_INSTALLER,
)
from robottelo.enums import InstallMethod, NetworkType
from robottelo.exceptions import (
    CLIReturnCodeError,
    DownloadFileError,
    NoManifestProvidedError,
    SatelliteHostError,
)
from robottelo.host_helpers.api_factory import APIFactory
from robottelo.host_helpers.cli_factory import CLIFactory
from robottelo.host_helpers.ui_factory import UIFactory
from robottelo.logging import logger
from robottelo.utils.installer import InstallerCommand


class EnablePluginsSatellite:
    """Miscellaneous settings helper methods"""

    def enable_puppet_satellite(self):
        self.register_to_cdn()
        enable_satellite_cmd = InstallerCommand(
            installer_args=PUPPET_SATELLITE_INSTALLER,
            installer_opts=PUPPET_COMMON_INSTALLER_OPTS,
        )
        result = self.execute(enable_satellite_cmd.get_command(), timeout='20m')
        assert result.status == 0
        assert 'Success!' in result.stdout
        return self


class ContentInfo:
    """Miscellaneous content helper methods"""

    def get_repo_files(self, repo_path, extension='rpm'):
        """Returns a list of repo files (for example rpms) in specific repository
        directory.

        :param str repo_path: unix path to the repo, e.g. '/var/lib/pulp/fooRepo/'
        :param str extension: extension of searched files. Defaults to 'rpm'
        :param str optional hostname: hostname or IP address of the remote host. If
            ``None`` the hostname will be get from ``main.server.hostname`` config.
        :return: list representing rpm package names
        :rtype: list
        """
        if not repo_path.endswith('/'):
            repo_path += '/'
        result = self.execute(
            f"find {repo_path} -name '*.{extension}' | awk -F/ '{{print $NF}}'",
        )
        if result.status != 0:
            raise CLIReturnCodeError(result.status, result.stderr, f'No .{extension} found')
        # strip empty lines and sort alphabetically (as order may be wrong because
        # of different paths)
        return sorted(repo_file for repo_file in result.stdout.splitlines() if repo_file)

    def get_repo_files_by_url(self, url, extension='rpm'):
        """Returns a list of repo files (for example rpms) in a specific repository
        published at some url.
        :param url: url where the repo or CV is published
        :param extension: extension of searched files. Defaults to 'rpm'
        :return:  list representing rpm package names
        """
        if not url.endswith('/'):
            url += '/'

        result = requests.get(url, verify=False)
        if result.status_code != 200:
            raise requests.HTTPError(f'{url} is not accessible')

        links = re.findall(r'(?<=href=").*?(?=">)', result.text)

        if 'Packages/' not in links:
            return sorted(line for line in links if extension in line)

        files = []
        subs = self.get_repo_files_by_url(f'{url}Packages/', extension='/')
        for sub in subs:
            files.extend(self.get_repo_files_by_url(f'{url}Packages/{sub}', extension))

        return sorted(files)

    def get_repomd(self, repo_url):
        """Fetches content of the repomd file of a repository

        :param repo_url: the 'Published_At' link of a repo
        :return: string with repomd content
        """
        repomd_path = 'repodata/repomd.xml'
        result = requests.get(f'{repo_url}/{repomd_path}', verify=False)
        if result.status_code != 200:
            raise requests.HTTPError(f'{repo_url}/{repomd_path} is not accessible')

        return result.text

    def get_repomd_revision(self, repo_url):
        """Fetches a revision of a repository.

        :param str repo_url: the 'Published_At' link of a repo
        :return: string containing repository revision
        :rtype: str
        """
        match = re.search('(?<=<revision>).*?(?=</revision>)', self.get_repomd(repo_url))
        if not match:
            raise ValueError(f'<revision> not found in repomd file of {repo_url}')

        return match.group(0)

    def checksum_by_url(self, url, sum_type='md5sum'):
        """Returns desired checksum of a file, accessible via URL. Useful when you want
        to calculate checksum but don't want to deal with storing a file and
        removing it afterwards.

        :param str url: URL of a file.
        :param str sum_type: Checksum type like md5sum, sha256sum, sha512sum, etc.
            Defaults to md5sum.
        :return str: string containing the checksum.
        :raises: AssertionError: If non-zero return code received (file couldn't be
            reached or calculation was not successful).
        """
        filename = url.split('/')[-1]
        ca_opt = f'--ca-certificate={self.ca_cert_file}'
        result = self.execute(f'wget -q --spider {ca_opt} {url}')
        if result.status != 0:
            raise AssertionError(f'Failed to get `{filename}` from `{url}`.')
        return self.execute(
            f'wget -qO - {ca_opt} {url} | tee {filename} | {sum_type} | awk \'{{print $1}}\''
        ).stdout.strip()

    def upload_manifest(self, org_id, manifest=None, interface='API', timeout=None):
        """Upload a manifest using the requested interface.

        :type org_id: int
        :type manifest: Manifester object
        :type interface: str
        :type timeout: int

        :return: the manifest upload result

        """
        if manifest is None:
            raise NoManifestProvidedError(
                "A subscription manifest is required but was not provided."
            )
        if timeout is None:
            # Set the timeout to 1500 seconds to align with the API timeout.
            timeout = 1500000
        if interface == 'CLI':
            self.put(f'{manifest.path}', f'{manifest.name}')
            result = self.cli.Subscription.upload(
                {'file': manifest.name, 'organization-id': org_id}, timeout=timeout
            )
        else:
            result = self.api.Subscription().upload(
                data={'organization_id': org_id}, files={'content': manifest}
            )
        return result

    def publish_content_view(self, org, repo_list, name=None):
        """This method publishes the content view for a given organization and repository list.

        :param str org: The name of the organization to which the content view belongs
        :param list or str repo_list:  A list of repositories or a single repository
        :param str name: Name of the Content View to create. Defaults to random string.

        :return: A dictionary containing the details of the published content view.
        """
        repo = repo_list if isinstance(repo_list, list) else [repo_list]
        name = name or gen_string('alpha')
        content_view = self.api.ContentView(organization=org, repository=repo, name=name).create()
        content_view.publish()
        return content_view.read()

    def move_pulp_archive(self, org, export_message, target=None):
        """
        Moves exported archive(s) and its metadata into import directory,
        sets ownership, returns import path
        """
        if target and isinstance(target, Host) and target.hostname != self.hostname:
            result = self.execute(
                f'sshpass -p "{settings.server.ssh_password}" rsync -e "ssh -o StrictHostKeyChecking=no" -aPz '
                f'{PULP_EXPORT_DIR}{org.name} root@{target.hostname}:{PULP_IMPORT_DIR}'
            )
            assert result.status == 0, (
                f'Archive transfer failed: {result.status=}\n{result.stdout}\n{result.stderr}'
            )
            self.execute(f'rm -rf {PULP_EXPORT_DIR}{org.name}')
            target.execute(f'chown -R pulp:pulp {PULP_IMPORT_DIR}')
        else:
            self.execute(
                f'rm -rf {PULP_IMPORT_DIR}{org.name} &&'
                f'mv {PULP_EXPORT_DIR}{org.name} {PULP_IMPORT_DIR} && '
                f'chown -R pulp:pulp {PULP_IMPORT_DIR}'
            )

        # removes everything before export path,
        # replaces EXPORT_PATH by IMPORT_PATH,
        # removes metadata filename
        return os.path.dirname(re.sub(rf'.*{PULP_EXPORT_DIR}', PULP_IMPORT_DIR, export_message))

    def get_reported_value(self, report_key):
        """
        Retrieves usage report values for a given key.

        In traditional deployments, runs satellite-maintain report generate.
        In containerized deployments, queries hosts directly via API for image-mode host counts.
        Aggregate metrics are unavailable in containerized Satellite (satellite-maintain not available).

        :param str report_key: The report key to retrieve. For image-mode hosts, use format
            'image_mode_hosts_by_os_count|<os_family>'
        :return: The reported value as a string, or empty string if not available
        :rtype: str
        """
        # Try satellite-maintain first (traditional deployments)
        result = self.execute(f'satellite-maintain report generate | grep -i "{report_key}"')
        if result.status == 0:
            return "".join(result.stdout.split(":", 1)[1].split())

        # Containerized deployments don't have satellite-maintain report
        # For image_mode_hosts_by_os_count, query hosts via API
        if 'image_mode_hosts_by_os_count|' in report_key:
            os_family = report_key.split('|')[1]
            # Count image-mode hosts for this OS family.
            # Note: bootc scoped_search fields live on Host (relation :content_facet)
            # and are addressed by their plain names — a 'content_facet.' prefix
            # makes Foreman raise 'Field ... not recognized for searching!'.
            # 'image_mode = true' is the purpose-built search for hosts with a
            # non-null bootc_booted_image (Katello ext_method find_by_image_mode).
            hosts = self.api.Host().search(
                query={
                    'search': f'facts.os_family = {os_family} AND image_mode = true',
                    'per_page': 1000,
                }
            )
            return str(len(hosts))

        # Dimensional keys (with |) are not available in condensed report - only aggregate metrics
        if '|' in report_key:
            return ''

        # In containerized Satellite, satellite-maintain is unavailable, so aggregate metrics
        # cannot be retrieved. Only image-mode host counts (which use API query above) are supported.
        return ''

    def get_reported_condensed_value(self, report_key):
        """
        Runs satellite-maintain report condense and extracts the value for a given key
        """
        result = self.cli.SatelliteMaintainReport.condense()
        assert result.status == 0, 'report failed'
        report = "{" + result.stdout.strip().split("{")[1]
        return json.loads(report)[report_key]

    def get_default_smart_proxy(self):
        """Get the default smart proxy with Pulpcore feature for this Satellite.

        This is useful for tests that need the content source smart proxy, which may
        have a different name than the satellite hostname in containerized deployments
        (e.g., hostname-pulp).

        :return: SmartProxy entity with Pulpcore feature
        :rtype: nailgun.entities.SmartProxy
        """
        return self.api.SmartProxy().search(
            query={'search': f'feature=Pulpcore and url ~ {self.hostname}'}
        )[0]


class DisconnectedInstall:
    """Disconnected Satellite installation helper methods."""

    def resolve_iso_url(self, url):
        """Resolve a URL pointing at a directory of ISO images to a single ISO image.

        Composes name their ISO images after the build, so that the URL of a Stream ISO
        changes with every compose. Given a directory URL, the newest binary DVD image of
        the host architecture published in it is picked, while a URL of an ISO image is
        returned unchanged. The source and boot images published alongside are skipped.

        :param url: URL of an ISO image, or of a directory index listing ISO images
        :return: URL of a single ISO image
        """
        if url.endswith('.iso'):
            return url
        index = self.execute(f'curl --fail --silent --location {url}')
        if index.status != 0:
            raise DownloadFileError(f'Unable to list the ISO images at {url}:\n{index.stderr}')
        images = sorted(
            {
                image
                for image in re.findall(r'[\w.+-]+\.iso', index.stdout)
                if self.arch in image and 'boot' not in image and 'source' not in image
            }
        )
        if not images:
            raise DownloadFileError(f'No {self.arch} ISO image is published at {url}')
        logger.info(f'Picked the newest ISO image {images[-1]} out of {images} published at {url}')
        return f'{url.rstrip("/")}/{images[-1]}'

    def download_iso(self, iso_url, download_dir='/root', timeout='60m'):
        """Download an ISO image onto the host.

        :param iso_url: URL of the ISO image, or of a directory the newest ISO image
            published in it is downloaded from
        :param download_dir: directory the ISO image is downloaded to
        :param timeout: timeout of the download, ISO images are large
        :return: path of the downloaded ISO image on the host
        """
        iso_url = self.resolve_iso_url(iso_url)
        iso_path = f'{download_dir}/{PurePath(iso_url).name}'
        result = self.execute(f'curl --fail --location --output {iso_path} {iso_url}', timeout)
        if result.status != 0:
            raise DownloadFileError(f'Unable to download {iso_url}:\n{result.stderr}')
        return iso_path

    def mount_iso(self, iso_path, mount_point):
        """Loop-mount an ISO image read-only.

        :param iso_path: path of the ISO image on the host
        :param mount_point: directory the ISO is mounted at, created when missing
        """
        self.execute(f'mkdir -p {mount_point}')
        result = self.execute(f'mount -o loop,ro {iso_path} {mount_point}')
        assert result.status == 0, f'Failed to mount {iso_path} at {mount_point}:\n{result.stderr}'

    def setup_offline_rhel_repos(self, mount_point, repos=('BaseOS', 'AppStream')):
        """Create dnf repositories served from a mounted RHEL binary DVD ISO.

        :param mount_point: directory the RHEL binary DVD ISO is mounted at
        :param repos: names of the repository directories present on the ISO
        """
        # The compose trees publish the ISO of every RHEL version, serving packages of
        # another version than the host runs would upgrade the base operating system
        iso_version = self.execute(
            "awk -F' = ' '/^\\[general\\]/{in_general=1; next} "
            "/^\\[/{in_general=0} "
            "in_general && $1==\"version\"{print $2; exit}' "
            f'{mount_point}/.treeinfo'
        ).stdout.strip()
        assert iso_version, f'Unable to detect the RHEL version from {mount_point}/.treeinfo'
        iso_version = Version(iso_version)
        assert iso_version.major == self.os_version.major, (
            f'The RHEL {iso_version} ISO does not match the RHEL {self.os_version} host'
        )
        if iso_version.minor != self.os_version.minor:
            logger.warning(
                f'The RHEL {iso_version} ISO serves packages of another minor version '
                f'than the RHEL {self.os_version} host runs'
            )
        missing = [
            repo
            for repo in repos
            if self.execute(f'[ -d {mount_point}/{repo}/repodata ]').status != 0
        ]
        assert not missing, f'Repositories {missing} not found on the ISO at {mount_point}'
        self.create_custom_repos(
            **{f'iso_{repo.lower()}': f'file://{mount_point}/{repo}' for repo in repos}
        )

    def disconnect_from_network(self):
        """Cut the host off from every external content source.

        Unregisters from the CDN and drops all repofiles and container registry
        credentials, so that neither dnf nor podman can reach the Red Hat CDN or
        the container registry.
        """
        self.unregister()
        self.execute('rm -rf /etc/yum.repos.d/*.repo')
        self.execute(f'rm -f {constants.PODMAN_AUTHFILE_PATH}')
        self.execute('podman logout --all')


class SystemInfo:
    """Things that needs access to satellite shell for gaining satellite system configuration"""

    @property
    def available_capsule_port(self):
        """returns a list of unused ports dedicated for fake capsules on satellite.

        This calls an ss command on the server prompting for a port range. ss
        returns a list of ports which have a PID assigned (a list of ports
        which are already used). This function then subtracts unavailable ports
        from the other ones and returns one of available ones randomly.

        :param port_pool: A list of ports used for fake capsules (for RHEL7+: don't
            forget to set a correct selinux context before otherwise you'll get
            Connection Refused error)

        :return: Random available port from interval <9091, 9190>.
        :rtype: int
        """
        port_pool_range = settings.fake_capsules.port_range
        if isinstance(port_pool_range, str):
            port_pool_range = tuple(port_pool_range.split('-'))
        if isinstance(port_pool_range, tuple) and len(port_pool_range) == 2:
            port_pool = range(int(port_pool_range[0]), int(port_pool_range[1]))
        else:
            raise TypeError(
                'Expected type of port_range is a tuple of 2 elements,'
                f'got {type(port_pool_range)} instead'
            )
        # returns a list of strings
        ss_cmd = self.execute(
            f"ss -tnaH sport ge {port_pool[0]} sport le {port_pool[-1]}"
            " | awk '{n=split($4, p, \":\"); print p[n]}' | sort -u"
        )
        if ss_cmd.stderr:
            raise CapsuleTunnelError(
                f'Failed to create ssh tunnel: Error getting port status: {ss_cmd.stderr}'
            )
        # converts a List of strings to a List of integers
        try:
            print(ss_cmd)
            used_ports = map(
                int, [val for val in ss_cmd.stdout.splitlines()[:-1] if val != 'Cannot stat file ']
            )

        except ValueError:
            raise CapsuleTunnelError(
                f'Failed parsing the port numbers from stdout: {ss_cmd.stdout.splitlines()[:-1]}'
            ) from None
        try:
            # take the list of available ports and return randomly selected one
            return random.choice([port for port in port_pool if port not in used_ports])
        except IndexError:
            raise CapsuleTunnelError(
                'Failed to create ssh tunnel: No more ports available for mapping'
            ) from None

    @contextlib.contextmanager
    def default_url_on_new_port(self, oldport, newport):
        """Creates context where the default capsule is forwarded on a new port

        :param int oldport: Port to be forwarded.
        :param int newport: New port to be used to forward `oldport`.

        :return: A string containing the new capsule URL with port.
        :rtype: str

        """

        def check_ncat_startup(pre_ncat_procs):
            post_ncat_procs = self.execute('pgrep ncat').stdout.splitlines()
            ncat_pid = set(post_ncat_procs).difference(set(pre_ncat_procs))
            if len(ncat_pid):
                return ncat_pid

            return None

        def start_ncat():
            pre_ncat_procs = self.execute('pgrep ncat').stdout.splitlines()
            with self.session.shell() as channel:
                # if ncat isn't backgrounded, it prevents the channel from closing
                nwtype = '6' if self.network_type == NetworkType.IPV6 else ''
                command = f'ncat -{nwtype}kl -p {newport} -c "ncat {self.hostname} {oldport}" &'
                logger.debug(f'Creating tunnel: {command}')
                channel.send(command)

                try:
                    return wait_for(
                        check_ncat_startup,
                        func_args=[pre_ncat_procs],
                        fail_condition=None,
                        timeout=5,
                        delay=0.5,
                    )[0]
                except TimedOutError as e:
                    err = channel.get_exit_signal()
                    logger.debug(f'Tunnel failed: {err}')
                    # Something failed, so raise an exception.
                    raise CapsuleTunnelError(f'Starting ncat failed: {err}') from e

        ncat_pid = start_ncat()
        try:
            forward_url = f'https://{self.hostname}:{newport}'
            logger.debug(f'Yielding capsule forward port url: {forward_url}')
            yield forward_url
        finally:
            logger.debug(f'Killing ncat pid: {ncat_pid}')
            self.execute(f'kill {ncat_pid.pop()}')

    def validate_pulp_filepath(
        self,
        org,
        dir_path,
        file_names=('*.json', '*.tar.gz'),
    ):
        """Checks the existence of certain files in a pulp dir"""
        extension_query = ' -o '.join([f'-name "{file}"' for file in file_names])
        result = self.execute(rf'find {dir_path}{org.name} -type f \( {extension_query} \)')
        return result.stdout


class ProvisioningSetup:
    """Provisioning tests setup helper methods"""

    def provisioning_ssh_jump_host(self):
        """Install the finish-provisioning SSH config and key in the foremanctl Foreman container."""
        file_path = settings.provisioning.ssh_jump_host.ssh_key_file_path
        private_key = settings.provisioning.ssh_jump_host.private_key
        private_key = private_key.replace(r'\r\n', '\n').replace(r'\n', '\n')
        private_key = '\n'.join(private_key.strip().splitlines()) + '\n'
        remote_config_path = '/etc/ssh/ssh_config.d/40-redhat.conf'

        ssh_config = settings.provisioning.ssh_jump_host.ssh_config
        dropin = '/etc/containers/systemd/foreman.container.d/90-robottelo-ssh.conf'
        # Finish the restart before any test copies SSH files into the new container.
        with FileLock(robottelo_tmp_dir / f'provision-ssh-env-{self.hostname}', timeout=600):
            if self.execute(f'test -f {dropin}').status:
                env = '[Container]\nEnvironment=FOREMAN_PROVISION_SSH_CONFIG=true\n'
                self.put(env, dropin, temp_file=True)
                result = self.execute('systemctl daemon-reload && systemctl restart foreman')
                if result.status:
                    self.execute(f'rm -f {dropin}')
                    raise SatelliteHostError(result.stderr)

        # self.put uploads to the Satellite host. Pass each file to the running container.
        staging = self.execute('mktemp -d /run/robottelo-ssh.XXXXXXXX')
        if staging.status:
            raise SatelliteHostError(staging.stderr)
        directory = staging.stdout.strip()
        podman = 'podman exec -i --user 0 foreman'
        try:
            for content, target, permissions in (
                (private_key, file_path, '-m 0600 -o foreman -g foreman'),
                (ssh_config, remote_config_path, '-m 0644'),
            ):
                self.put(content, f'{directory}/input', temp_file=True)
                # Rename the completed file so parallel tests always read a complete key or config.
                temporary = f'{target}.{PurePath(directory).name}'
                install = (
                    'trap \'rm -f -- "$1"\' EXIT\n'
                    'install -d -m 0700 -o foreman -g foreman ~foreman/.ssh\n'
                    f'install -D {permissions} /dev/stdin "$1"\n'
                    'mv -fT -- "$1" "$2"'
                )
                command = shlex.join(['sh', '-ec', install, 'sh', temporary, target])
                result = self.execute(f'{podman} {command} < {shlex.quote(directory)}/input')
                if result.status:
                    raise SatelliteHostError(f'Could not install {target}: {result.stderr}')
        finally:
            self.execute(f'rm -rf -- {shlex.quote(directory)}')

    def configure_libvirt_cr(self, server_fqdn=settings.libvirt.libvirt_hostname):
        """Configures Libvirt ComputeResource to communicate with Satellite

        :param server_fqdn: Libvirt server FQDN
        :return: None
        """
        if self.install_method == InstallMethod.FOREMANCTL:
            # Foremanctl keeps the application user inside the container, not on the host.
            self._configure_foremanctl_libvirt_cr(server_fqdn)
            return

        # Generate SSH key-pair for foreman user and copy public key to libvirt server
        self.execute('sudo -u foreman ssh-keygen -q -t rsa -f ~foreman/.ssh/id_rsa -N "" <<< y')
        self.execute('echo "StrictHostKeyChecking accept-new" >> ~foreman/.ssh/config')
        self.execute(
            f'sshpass -p {settings.server.ssh_password} ssh-copy-id -o StrictHostKeyChecking=no '
            f'-i ~foreman/.ssh/id_rsa root@{server_fqdn}'
        )
        # Install libvirt-client, and verify foreman user is able to communicate with Libvirt server
        self.register_to_cdn()
        self.execute('dnf -y --disableplugin=foreman-protector install libvirt-client')
        result = self.execute(
            f'su foreman -s /bin/bash -c "virsh -c qemu+ssh://root@{server_fqdn}/system list"'
        )
        assert result.status == 0, f"{result.status=}\n{result.stdout=}\n{result.stderr=}"

    def _configure_foremanctl_libvirt_cr(self, server_fqdn):
        """Configure SSH access for Foreman's containerized application user."""
        # Read the account from the image instead of assuming a fixed UID or home directory.
        account = self.execute('podman exec foreman getent passwd foreman')
        assert account.status == 0, (
            f'Could not find the foreman account in the Foreman container:\n'
            f'{account.stdout=}\n{account.stderr=}'
        )
        account_fields = account.stdout.strip().split(':')
        assert len(account_fields) == 7, (
            f'Unexpected foreman account entry in the Foreman container: {account.stdout!r}'
        )
        assert account_fields[0] == 'foreman', (
            f'Unexpected user in the Foreman container account entry: {account.stdout!r}'
        )
        foreman_uid, foreman_gid, foreman_home = (
            account_fields[2],
            account_fields[3],
            account_fields[5],
        )
        assert foreman_uid.isdecimal(), f'Invalid foreman UID: {foreman_uid!r}'
        assert foreman_gid.isdecimal(), f'Invalid foreman GID: {foreman_gid!r}'
        assert foreman_home.startswith('/'), f'Invalid foreman home directory: {foreman_home!r}'
        assert ':' not in foreman_home, f'Invalid foreman home directory: {foreman_home!r}'
        ssh_dir = f'{foreman_home.rstrip("/")}/.ssh'
        container_identity = f'{ssh_dir}/id_rsa'
        container_config = f'{ssh_dir}/config'

        # Workers sharing this Satellite may need to register it temporarily to install sshpass.
        with FileLock(robottelo_tmp_dir / f'libvirt-sshpass-{self.hostname}', timeout=600):
            if self.execute('rpm -q sshpass').status != 0:
                was_subscribed = self.subscribed
                if not was_subscribed:
                    self.register_to_cdn()
                try:
                    result = self.execute('dnf -y install sshpass')
                    assert result.status == 0, (
                        f'Failed to install sshpass on {self.hostname}: {result.status=}\n'
                        f'{result.stdout}\n{result.stderr}'
                    )
                finally:
                    if not was_subscribed:
                        self.unregister()

        key_dir_result = self.execute('mktemp -d /tmp/robottelo-libvirt.XXXXXX')
        assert key_dir_result.status == 0, (
            f'Could not create a temporary SSH key directory:\n'
            f'{key_dir_result.stdout=}\n{key_dir_result.stderr=}'
        )
        key_dir = key_dir_result.stdout.strip()
        identity = f'{key_dir}/id_rsa'
        public_identity = f'{identity}.pub'

        try:
            # Reuse the container key so repeated setup does not add new keys to authorized_keys.
            key_check = (
                f'test -s {shlex.quote(container_identity)} && '
                f'test -s {shlex.quote(f"{container_identity}.pub")}'
            )
            existing_key = self.execute(
                f'podman exec --user 0 foreman sh -c {shlex.quote(key_check)}'
            )
            if existing_key.status:
                # Create the initial SSH key pair on the Satellite, then copy it into Foreman's container.
                result = self.execute(f'ssh-keygen -q -t rsa -f {shlex.quote(identity)} -N ""')
                assert result.status == 0, f'{result.status=}\n{result.stdout=}\n{result.stderr=}'

                for source, destination in (
                    (identity, container_identity),
                    (public_identity, f'{container_identity}.pub'),
                ):
                    result = self.execute(
                        f'podman cp {shlex.quote(source)} {shlex.quote(f"foreman:{destination}")}'
                    )
                    assert result.status == 0, (
                        f'{result.status=}\n{result.stdout=}\n{result.stderr=}'
                    )
            else:
                # ssh-copy-id needs both key files to detect an already-installed key.
                for source in (container_identity, f'{container_identity}.pub'):
                    result = self.execute(
                        f'podman cp {shlex.quote(f"foreman:{source}")} {shlex.quote(key_dir)}'
                    )
                    assert result.status == 0, (
                        f'{result.status=}\n{result.stdout=}\n{result.stderr=}'
                    )

            # ssh-copy-id runs on the host; it installs the public half on the libvirt server.
            result = self.execute(
                f'sshpass -p {shlex.quote(settings.server.ssh_password)} ssh-copy-id '
                f'-o StrictHostKeyChecking=no -i {shlex.quote(identity)} '
                f'{shlex.quote(f"root@{server_fqdn}")}'
            )
            assert result.status == 0, f'{result.status=}\n{result.stdout=}\n{result.stderr=}'

            # Keep any existing SSH settings, adding non-interactive host-key acceptance once.
            strict_host_checking = 'StrictHostKeyChecking accept-new'
            config_command = (
                f'touch {shlex.quote(container_config)} && '
                f'if ! grep -qFx {shlex.quote(strict_host_checking)} '
                f'{shlex.quote(container_config)}; then '
                f'printf "%s\\n" {shlex.quote(strict_host_checking)} '
                f'>> {shlex.quote(container_config)}; fi'
            )
            permissions_command = ' && '.join(
                (
                    f'chown -R {foreman_uid}:{foreman_gid} {shlex.quote(ssh_dir)}',
                    f'chmod 0700 {shlex.quote(ssh_dir)}',
                    f'chmod 0600 {shlex.quote(container_identity)}',
                    f'chmod 0644 {shlex.quote(f"{container_identity}.pub")}',
                    f'chmod 0600 {shlex.quote(container_config)}',
                )
            )
            for command in (config_command, permissions_command):
                result = self.execute(f'podman exec --user 0 foreman sh -c {shlex.quote(command)}')
                assert result.status == 0, f'{result.status=}\n{result.stdout=}\n{result.stderr=}'

            # Verify SSH using the same container account and home that libvirt will use.
            result = self.execute(
                f'podman exec --user {foreman_uid}:{foreman_gid} '
                f'--env HOME={shlex.quote(foreman_home)} foreman ssh '
                f'-i {shlex.quote(container_identity)} -o BatchMode=yes '
                f'-o IdentitiesOnly=yes {shlex.quote(f"root@{server_fqdn}")} true'
            )
            assert result.status == 0, (
                f'Foreman container could not SSH to the Libvirt server:\n'
                f'{result.status=}\n{result.stdout=}\n{result.stderr=}'
            )
        finally:
            self.execute(f'rm -rf -- {shlex.quote(key_dir)}')

    def provisioning_cleanup(self, hostname, interface='API'):
        if interface == 'CLI':
            if self.cli.Host.exists(search=('name', hostname)):
                self.cli.Host.delete({'name': hostname})
            assert not self.cli.Host.exists(search=('name', hostname))
        else:
            host = self.api.Host().search(query={'search': f'name="{hostname}"'})
            if host:
                host[0].delete()
            assert not self.api.Host().search(query={'search': f'name={hostname}'})
        # Workaround SAT-28381
        if self.network_type == NetworkType.IPV4:
            assert self.execute('cat /dev/null > /var/lib/dhcpd/dhcpd.leases').status == 0
            assert self.execute('systemctl restart dhcpd').status == 0
            # Workaround BZ: 2207698
            assert self.cli.Service.restart().status == 0

    def get_secureboot_packages_with_version(self, server_url, prefix):
        """Find the package URL that ends with a version number in the repository/file server.

        :param: str server_url: The base URL of the repository/file server.
        :param: str prefix: prefix of the package/file you're looking for (e.g. 'grub2-efi-x64').

        :return: URL of the package with a version number at the end found in the repository
        """
        # Ensure the server URL ends with '/'
        if not server_url.endswith('/'):
            server_url += '/'

        # Fetch the HTML directory listing
        with urlopen(server_url) as response:
            html = response.read().decode()

        # Use regex to find all href links in the directory listing
        files = re.findall(r'href="([^"]+)"', html)

        # Filter the files that start with the given prefix and have a version pattern (like grub2-efi-x64-2.12-13.el10.x86_64.rpm)
        versioned_files = [
            f
            for f in files
            if f.startswith(prefix) and re.search(r'[\d\.\-]+(?:\.el\d+)?\.x86_64\.rpm$', f)
        ]

        if not versioned_files:
            raise Exception(f'No matching files found with prefix and version: {prefix}')

        # Return the first matching file (it should have a version number at the end)
        selected_package = versioned_files[0]

        # Join the base server URL with the matched file name (if needed)
        return urljoin(server_url, selected_package)


class Factories:
    """Mixin that provides attributes for each factory type"""

    @property
    def cli_factory(self):
        if not getattr(self, '_cli_factory', None):
            self._cli_factory = CLIFactory(self)
        return self._cli_factory

    @property
    def api_factory(self):
        if not getattr(self, '_api_factory', None):
            self._api_factory = APIFactory(self)
        return self._api_factory

    @lru_cache
    def ui_factory(self, session):
        return UIFactory(self, session=session)


class IoPSetup:
    """Helper for configuring on prem Insights Advisor engine."""

    @staticmethod
    def get_iop_image_paths():
        return {
            f'iop::{service}::image': path
            for service, path in settings.rh_cloud.iop.image_paths.items()
        }

    def configure_iop(self):
        """Configure on prem Advisor engine on Satellite.

        Based on install_method: foremanctl uses ``foremanctl deploy --add-feature iop``,
        installer uses ``satellite-installer --enable-iop --iop-ensure present``.
        """
        logger.info('Configuring Satellite with local Red Hat Lightspeed')

        self.register_to_cdn()
        self.setup_rhel_repos()
        self.setup_satellite_repos()

        self.ensure_podman_installed()

        iop_settings = settings.rh_cloud.iop
        self.podman_login(iop_settings.username, iop_settings.token, iop_settings.registry)
        self.podman_login(
            iop_settings.stage_username, iop_settings.stage_token, iop_settings.stage_registry
        )

        self.enable_ipv6_podman_proxy()

        if self.install_method == InstallMethod.FOREMANCTL:
            result = self.execute('foremanctl deploy --add-feature iop', timeout='30m')
        else:
            # Set up container image path overrides for satellite-installer
            if image_paths := self.get_iop_image_paths():
                custom_hiera = f'{robottelo_tmp_dir}/custom-hiera.yaml'

                with open(custom_hiera, 'w') as f:
                    yaml.dump(
                        image_paths,
                        f,
                        sort_keys=False,
                        default_flow_style=False,
                    )
                self.put(custom_hiera, '/etc/foreman-installer/custom-hiera.yaml')

            command = InstallerCommand(
                'enable-iop',
                iop_ensure='present',
                scenario='satellite',
                foreman_initial_admin_password=settings.server.admin_password,
            ).get_command()

            result = self.execute(command, timeout='30m')

        if result.status != 0:
            raise SatelliteHostError(f'Failed to configure IoP: {result.stdout}')
        if not self.iop_enabled:
            raise SatelliteHostError('IoP is not enabled')

    def uninstall_iop(self):
        if not self.iop_enabled:
            logger.info('IoP is already disabled. Skipping uninstallation.')
            return

        if self.install_method == InstallMethod.FOREMANCTL:
            result = self.execute('foremanctl deploy --remove-feature iop', timeout='30m')
        else:
            command = InstallerCommand(iop_ensure='absent').get_command()
            result = self.execute(command, timeout='30m')

        if result.status != 0:
            raise SatelliteHostError(f'Failed to disable IoP: {result.stdout}')
        if self.iop_enabled:
            raise SatelliteHostError('IoP is not disabled')


class AnsibleCollectionSetup:
    """Helper for configuring Satellite to be able to run AnsibleCollection test suite."""

    def install_ansible_roles(self, role_names):
        """Install standalone Galaxy roles in the proxy's mounted roles directory."""
        self._install_ansible_content('role', role_names)

    def install_ansible_collections(self, collection_names):
        """Install Ansible collections in the proxy's mounted collections directory."""
        self._install_ansible_content('collection', collection_names)

    def _install_ansible_content(self, kind, names):
        if not names:
            return
        base = PurePath(constants.ANSIBLE_ROLES_PATH).parent
        proxy_env = (
            f'HTTPS_PROXY={shlex.quote(settings.http_proxy.http_proxy_ipv6_url)} '
            if not self.network_type.has_ipv4
            else ''
        )
        with FileLock(robottelo_tmp_dir / f'ansible-roles-{self.hostname}', timeout=600):
            result = self.execute('command -v ansible-galaxy || dnf install -y ansible-core')
            assert result.status == 0, f'Failed to install ansible-galaxy: {result.stderr}'
            arguments = shlex.join(dict.fromkeys(names))
            # Ignore host-only collections and stage files on the container-readable mount.
            result = self.execute(
                f'ANSIBLE_COLLECTIONS_PATH={base}/collections '
                f'ANSIBLE_LOCAL_TEMP={base}/.tmp {proxy_env}'
                f'ansible-galaxy {kind} install -p {base}/{kind}s -- {arguments}',
                timeout='10m',
            )
            assert result.status == 0, f'Failed to install Ansible {kind}s: {result.stderr}'

    def configure_fam(self):
        self.register_to_cdn()
        # The tests need pytest, which is only available in codeready-builder
        self.enable_repo(f'codeready-builder-for-rhel-{self.os_version.major}-x86_64-rpms')

        python = 'python3.12' if self.os_version.major == 9 else 'python3'

        self.execute(
            f'dnf install -y ansible-collection-redhat-satellite ansible-core make python3-rpm python3-requests {python}-pytest {python}-pip'
        )
        self.execute(f'{python} -m pip install ansible-runner')
        self.execute(
            'chmod +x /usr/share/ansible/collections/ansible_collections/redhat/satellite/tests/vcr_python_wrapper.py'
        )

        self.put(
            settings.fam.compute_profile.to_yaml(),
            f'{FAM_ROOT_DIR}/tests/test_playbooks/vars/compute_profile.yml',
            temp_file=True,
        )

        # Create fake galaxy.yml to make Makefile happy.
        # The data in the file is unused, but not being able to load it produces errors in the
        # logs and is confusing when searching for an actual problem during testing.
        self.put(
            yaml.safe_dump({'name': 'satellite', 'namespace': 'redhat', 'version': '1.0.0'}),
            f'{FAM_ROOT_DIR}/galaxy.yml',
            temp_file=True,
        )

        # Edit Makefile to not try to rebuild the collection when tests run
        self.execute(f"sed -i '/^live/ s/$(MANIFEST)//' {FAM_ROOT_DIR}/Makefile")

        # Edit inventory configurations
        self.execute(
            f"sed -i '/url/ s#http.*#https://{self.hostname}#' {FAM_ROOT_DIR}/tests/inventory/*.foreman.yml {FAM_ROOT_DIR}/tests/test_playbooks/vars/inventory.yml"
        )
        self.execute(
            f"sed -i '/inventory_use_container/ s#true#false#' {FAM_ROOT_DIR}/tests/test_playbooks/vars/inventory.yml"
        )

        # Edit content_import tests
        # They need to extract data on the Foreman/Satellite machine and use "hosts: foreman" for that
        # As we're running locally, we can use "hosts: localhost" instead
        self.execute(
            f"sed -i '/hosts:/ s/foreman/localhost/' {FAM_ROOT_DIR}/tests/test_playbooks/content_import_*.yml"
        )
        if self.install_method == InstallMethod.FOREMANCTL:
            # The tests need to ensure the imported content can be read by pulp and chown it to `pulp:pulp`.
            # As pulp is running in containers now, there is no `pulp` user/group on the host where the tests run,
            # so we create them manually.
            self.execute(
                'groupadd --system --gid 700 pulp && useradd --system --uid 700 --gid pulp --no-create-home pulp'
            )
