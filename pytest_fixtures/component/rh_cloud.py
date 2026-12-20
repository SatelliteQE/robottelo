import base64
import json

from manifester import Manifester
import pytest
from wait_for import TimedOutError, wait_for

from robottelo.config import settings
from robottelo.constants import (
    CAPSULE_REGISTRATION_OPTS,
    DEFAULT_ARCHITECTURE,
    REPOS,
    VULNERABLE_PACKAGES,
)
from robottelo.logging import logger


def _activation_key_content_payload(module_target_sat_insights, organization):
    """Build ActivationKey content payload compatible with Nailgun schema."""
    content_view = organization.default_content_view
    environment = module_target_sat_insights.api.LifecycleEnvironment(id=organization.library.id)
    activation_key_fields = module_target_sat_insights.api.ActivationKey()._fields

    if {'content_view', 'environment'}.issubset(activation_key_fields):
        return {'content_view': content_view, 'environment': environment}

    if 'content_view_environment_ids' in activation_key_fields:
        cvenv_id = module_target_sat_insights.api_factory.get_cvenv_id(content_view, environment)
        return {'content_view_environment_ids': [cvenv_id]}

    raise RuntimeError(f'Unsupported ActivationKey schema fields: {list(activation_key_fields)}')


def enable_insights(host, satellite, org, activation_key):
    """Configure remote execution and insights-client on a host"""
    host.configure_rex(satellite=satellite, org=org, register=False)
    host.configure_insights_client(
        satellite=satellite,
        activation_key=activation_key,
        org=org,
        rhel_distro=f'rhel{host.os_version.major}',
    )
    is_iop = satellite.iop_enabled
    # Status may change the local marker; preserve IoP's pre-status fallback.
    local_registered = (
        is_iop
        and host.execute('test -f "${INSIGHTS_CONF_DIR:-/etc/insights-client}/.registered"').status
        == 0
    )
    result = host.check_insights_registration(satellite)
    is_registered = result.status == 0 or local_registered
    assert is_registered, f'insights-client not registered on {host.hostname}: {result.stdout}'
    # Sync inventory if using hosted Insights
    if not is_iop:
        satellite.generate_inventory_report(org)
        satellite.sync_inventory_status(org)


def enable_insights_compliance(host, satellite, org, activation_key):
    """Configure remote execution and insights-client on a host"""
    host.configure_rex(satellite=satellite, org=org, register=False)
    host.configure_insights_client(
        satellite=satellite,
        activation_key=activation_key,
        org=org,
        rhel_distro=f'rhel{host.os_version.major}',
    )
    result = host.execute('insights-client --status')
    # Accept either API confirmation (hosted Insights) or local registration (IoP)
    got_api_confirmation = (
        result.status == 0 and 'Insights API confirms registration' in result.stdout
    )
    local_registered = 'System is registered locally via .registered file' in result.stdout
    is_registered = got_api_confirmation or local_registered
    assert is_registered, f'insights-client not registered on {host.hostname}: {result.stdout}'
    # Sync inventory if using hosted Insights
    # if not satellite.iop_enabled:
    satellite.generate_inventory_report(org)
    satellite.sync_inventory_status(org)


@pytest.fixture(scope='module')
def module_target_sat_insights(request, module_target_sat):
    """
    A module-level fixture to provide a Satellite configured for Insights.
    By default, it returns the existing Satellite provided by module_target_sat.

    If parametrized with a false value, then it will deploy and return a Satellite with
    iop-advisor-engine (local Insights advisor) configured.
    """
    hosted_insights = getattr(request, 'param', True)
    return module_target_sat if hosted_insights else request.getfixturevalue('module_satellite_iop')


@pytest.fixture(scope='module')
def module_els_manifest():
    """Module-scoped ELS manifest

    Uses a different manifest (els_rhel_manifest) than module_sca_manifest
    (golden_ticket) so we get a different allocation/export and avoid the Candlepin error
    'This subscription management application has already been imported by another owner'.
    """
    with Manifester(manifest_category=settings.manifest.els_rhel_manifest) as manifest:
        yield manifest


@pytest.fixture(scope='module')
def module_els_manifest_org(module_target_sat_insights, module_els_manifest):
    """A module level fixture to get organization with els manifest."""
    org = module_target_sat_insights.api.Organization().create()
    module_target_sat_insights.upload_manifest(org.id, module_els_manifest.content)
    return org


@pytest.fixture(scope='module')
def rhcloud_manifest_org(module_target_sat_insights, module_sca_manifest):
    """A module level fixture to get organization with manifest."""
    org = module_target_sat_insights.api.Organization().create()
    module_target_sat_insights.upload_manifest(org.id, module_sca_manifest.content)
    proxy = module_target_sat_insights.nailgun_smart_proxy.read()
    if org.id not in [proxy_org.id for proxy_org in proxy.organization]:
        proxy.organization = [*proxy.organization, org]
        proxy.update(['organization'])
    return org


@pytest.fixture(scope='module')
def rhcloud_activation_key(module_target_sat_insights, rhcloud_manifest_org):
    """A module-level fixture to create an Activation key in rhcloud_manifest_org"""
    return module_target_sat_insights.api.ActivationKey(
        **_activation_key_content_payload(module_target_sat_insights, rhcloud_manifest_org),
        organization=rhcloud_manifest_org,
        service_level='Self-Support',
        purpose_usage='test-usage',
        purpose_role='test-role',
    ).create()


@pytest.fixture(scope='module')
def activation_key_with_els_manifest_org(module_target_sat_insights, module_els_manifest_org):
    """A module-level fixture to create an Activation key in module_els_manifest_org"""
    return module_target_sat_insights.api.ActivationKey(
        **_activation_key_content_payload(module_target_sat_insights, module_els_manifest_org),
        organization=module_els_manifest_org,
    ).create()


@pytest.fixture(scope='module')
def rhcloud_registered_hosts(
    rhcloud_activation_key, rhcloud_manifest_org, mod_content_hosts, module_target_sat_insights
):
    """Fixture that registers content hosts to Satellite and Insights."""
    for vm in mod_content_hosts:
        vm.configure_insights_client(
            satellite=module_target_sat_insights,
            activation_key=rhcloud_activation_key,
            org=rhcloud_manifest_org,
            rhel_distro=f"rhel{vm.os_version.major}",
        )
        assert vm.subscribed
    return mod_content_hosts


@pytest.fixture
def rhel_insights_vm(
    module_target_sat_insights,
    rhcloud_activation_key,
    rhcloud_manifest_org,
    rhel_contenthost,
):
    """A function-level fixture to create rhel content host registered with insights."""
    enable_insights(
        rhel_contenthost, module_target_sat_insights, rhcloud_manifest_org, rhcloud_activation_key
    )
    return rhel_contenthost


@pytest.fixture
def rhel_insights_vm_compliance(
    module_target_sat_insights,
    rhcloud_activation_key,
    rhcloud_manifest_org,
    rhel_contenthost,
):
    """A function-level fixture to create rhel content host registered with insights."""
    enable_insights_compliance(
        rhel_contenthost, module_target_sat_insights, rhcloud_manifest_org, rhcloud_activation_key
    )
    return rhel_contenthost


@pytest.fixture
def rhel_insights_vms(
    module_target_sat_insights,
    rhcloud_activation_key,
    rhcloud_manifest_org,
    content_hosts,
):
    """A function-level fixture to create rhel content hosts registered with insights."""
    for content_host in content_hosts:
        enable_insights(
            content_host, module_target_sat_insights, rhcloud_manifest_org, rhcloud_activation_key
        )
    return content_hosts


@pytest.fixture
def inventory_settings(module_target_sat_insights):
    hostnames_setting = module_target_sat_insights.update_setting(
        'obfuscate_inventory_hostnames', False
    )
    ip_setting = module_target_sat_insights.update_setting('obfuscate_inventory_ips', False)
    packages_setting = module_target_sat_insights.update_setting(
        'exclude_installed_packages', False
    )
    parameter_tags_setting = module_target_sat_insights.update_setting(
        'include_parameter_tags', False
    )

    yield

    module_target_sat_insights.update_setting('obfuscate_inventory_hostnames', hostnames_setting)
    module_target_sat_insights.update_setting('obfuscate_inventory_ips', ip_setting)
    module_target_sat_insights.update_setting('exclude_installed_packages', packages_setting)
    module_target_sat_insights.update_setting('include_parameter_tags', parameter_tags_setting)


@pytest.fixture(scope='module')
def rhcloud_capsule(
    module_capsule_host, module_target_sat_insights, rhcloud_manifest_org, default_location
):
    """Configure the capsule instance with the satellite from settings.server.hostname"""
    org = rhcloud_manifest_org
    module_capsule_host.capsule_setup(
        sat_host=module_target_sat_insights, **CAPSULE_REGISTRATION_OPTS
    )
    module_target_sat_insights.cli.Capsule.update(
        {
            'name': module_capsule_host.hostname,
            'organization-ids': org.id,
            'location-ids': default_location.id,
        }
    )
    return module_capsule_host


REPOSCAN_QUADLET = '/etc/containers/systemd/iop-service-vmaas-reposcan.container'
REPOSCAN_QUADLET_BACKUP = f'{REPOSCAN_QUADLET}.robottelo.bak'
REPOSCAN_SERVICE = 'iop-service-vmaas-reposcan'
REPOSCAN_API_URL = 'http://localhost:8000'
REPOSCAN_CSAF_SYNC_API = f'{REPOSCAN_API_URL}/api/v1/sync/csaf'
CSAF_VEX_SOURCE_URL = 'https://security.access.redhat.com/data/csaf/v2/vex'
IOP_VEX_MANUAL_ARCHIVE = '/var/lib/foreman/vex-latest.tar.zst'
IOP_VEX_GATEWAY_DIR = '/var/www/html/pub/iop/data/csaf/v2/vex'


def required_csaf_cves():
    """Return the CVEs the vulnerability tests assert on.

    Derived from constants.VULNERABLE_PACKAGES so the mock CSAF archive stays in
    sync with the packages the tests actually downgrade. Adding a RHEL version
    there automatically widens the archive.
    """
    cves = {cve for entry in VULNERABLE_PACKAGES.values() for cve in entry['cves']}
    return sorted(cves)


def build_mock_csaf_archive(satellite, cves):
    """Build a minimal CSAF VEX archive containing only the given CVEs.

    Downloads the per-CVE VEX JSON documents from the Red Hat CSAF mirror and
    repackages them as vex-latest.tar.zst, the file name IoP's offline mode
    expects. Reposcan's IoP mode reads CVE timestamps straight out of the
    tarball's JSON files, so only the .json suffix and the document structure
    matter -- the internal directory layout is irrelevant.

    Args:
        satellite: Satellite instance to build the archive on.
        cves: Iterable of CVE IDs to include.

    Returns:
        Path to the built archive on the Satellite.
    """
    result = satellite.execute('mktemp -d /tmp/mock-csaf-XXXXXXXX')
    assert result.status == 0, f'Failed to create CSAF staging directory: {result.stderr}'
    workdir = result.stdout.strip()
    assert satellite.execute(f'mkdir -p {workdir}/vex').status == 0, (
        f'Failed to create CSAF staging directory {workdir}/vex'
    )

    assert satellite.execute('command -v zstd').status == 0, (
        'zstd is required to build the mock CSAF VEX archive'
    )

    for cve in cves:
        year = cve.split('-')[1]
        filename = f'{cve.lower()}.json'
        url = f'{CSAF_VEX_SOURCE_URL}/{year}/{filename}'
        result = satellite.execute(f'curl -sSf -o {workdir}/vex/{filename} "{url}"')
        assert result.status == 0, f'Failed to download CSAF VEX document {url}: {result.stderr}'

    # Reposcan parses document.tracking.current_release_date out of every .json in
    # the tarball; a truncated or HTML error page here fails the sync much later
    # and far less legibly, so validate up front.
    validate = satellite.execute(
        f'python3 -c "import glob, json; '
        f"[json.load(open(f))['document']['tracking']['current_release_date'] "
        f"for f in glob.glob('{workdir}/vex/*.json')]\""
    )
    assert validate.status == 0, (
        f'Downloaded CSAF documents are not valid VEX JSON: {validate.stderr}'
    )

    archive = f'{workdir}/vex-latest.tar.zst'
    result = satellite.execute(f'tar --zstd -cf {archive} -C {workdir} vex')
    assert result.status == 0, f'Failed to build mock CSAF archive: {result.stderr}'

    logger.info(f'Built mock CSAF archive with {len(cves)} CVEs: {", ".join(cves)}')
    return archive


def install_mock_csaf_archive(satellite, archive):
    """Place the mock archive in IoP's offline-mode override location.

    iop-vex-download.path watches IOP_VEX_MANUAL_ARCHIVE and copies it to the
    gateway-served directory on change. Writing to a staging name and renaming
    into place keeps that a single event -- a non-atomic copy fires the watcher
    once per write and can trip systemd's start limit on iop-vex-download.
    """
    staging = f'{IOP_VEX_MANUAL_ARCHIVE}.staging'
    result = satellite.execute(
        f'cp -f {archive} {staging} && mv -f {staging} {IOP_VEX_MANUAL_ARCHIVE}'
    )
    assert result.status == 0, f'Failed to install mock CSAF archive: {result.stderr}'

    # Offline mode copies only the tarball. A cached signature from the real
    # dataset would no longer match the mock archive.
    satellite.execute(f'rm -f {IOP_VEX_GATEWAY_DIR}/*.asc')

    result = satellite.execute('systemctl start iop-vex-download.service')
    assert result.status == 0, (
        f'Failed to publish mock CSAF archive to the gateway: {result.stderr}'
    )


def configure_reposcan_for_mock_csaf(satellite):
    """Disable CSAF signature verification so reposcan accepts the mock archive.

    The mock archive is repackaged locally and therefore not signed with Red Hat's
    CSAF key, so verification must be off. Any SYNC_CSAF/SYNC_CPE opt-outs are
    stripped at the same time -- those skip CSAF ingestion entirely and would
    defeat the point of seeding the archive.
    """
    assert satellite.execute(f'test -f {REPOSCAN_QUADLET}').status == 0, (
        f'Reposcan quadlet {REPOSCAN_QUADLET} not found. '
        'Mock CSAF seeding requires a containerized IoP deployment.'
    )

    # -n so repeated module runs never overwrite the pristine copy with a patched one.
    satellite.execute(f'cp -n {REPOSCAN_QUADLET} {REPOSCAN_QUADLET_BACKUP}')

    result = satellite.execute(
        f"sed -i '/Environment=CSAF_VEX_SIGNATURE_VERIFY=/d; "
        f"/Environment=SYNC_CSAF=/d; /Environment=SYNC_CPE=/d' {REPOSCAN_QUADLET}"
    )
    assert result.status == 0, f'Failed to clean reposcan quadlet: {result.stderr}'

    result = satellite.execute(
        f"sed -i '/^\\[Container\\]/a Environment=CSAF_VEX_SIGNATURE_VERIFY=no' {REPOSCAN_QUADLET}"
    )
    assert result.status == 0, f'Failed to modify reposcan quadlet: {result.stderr}'

    assert satellite.execute('systemctl daemon-reload').status == 0, (
        'systemctl daemon-reload failed'
    )
    result = satellite.execute(f'systemctl restart {REPOSCAN_SERVICE}')
    assert result.status == 0, f'Failed to restart {REPOSCAN_SERVICE}: {result.stderr}'

    # Assert the variable actually reached the container. Editing the quadlet and
    # reloading can both succeed while the running container keeps the old env.
    env = satellite.execute(f'podman exec {REPOSCAN_SERVICE} env')
    assert 'CSAF_VEX_SIGNATURE_VERIFY=no' in env.stdout, (
        f'CSAF_VEX_SIGNATURE_VERIFY did not reach the {REPOSCAN_SERVICE} container'
    )


def csaf_file_count(satellite):
    """Return the number of rows in vmaas_db.csaf_file, or -1 if unreadable."""
    result = satellite.execute(
        "podman exec postgresql psql -U vmaas_admin -d vmaas_db -tAc "
        "'select count(*) from csaf_file;'"
    )
    count = result.stdout.strip()
    return int(count) if result.status == 0 and count.isdigit() else -1


def trigger_csaf_sync(satellite, expected_count):
    """Force a full CSAF resync and wait for the mock dataset to land."""
    # The container can start before the Reposcan API is ready to accept requests.
    wait_for(
        satellite.execute,
        func_args=[
            f'podman exec {REPOSCAN_SERVICE} curl -fsS --max-time 10 {REPOSCAN_API_URL}/healthz'
        ],
        fail_condition=lambda result: result.status != 0,
        timeout=120,
        delay=3,
        message='VMaaS Reposcan API readiness',
    )
    identity = base64.b64encode(
        json.dumps({'identity': {'associate': {'email': 'test@redhat.com'}}}).encode()
    ).decode()
    result = satellite.execute(
        f'podman exec {REPOSCAN_SERVICE} curl -sS -X PUT '
        f'-H "x-rh-identity: {identity}" "{REPOSCAN_CSAF_SYNC_API}?sync_all=true"'
    )
    assert result.status == 0, f'Failed to trigger CSAF sync: {result.stderr}'

    # store() prunes CVEs absent from the new archive, so the table converges on
    # exactly the mock CVEs. A count far above that means the full Red Hat
    # dataset is still being ingested and the seeding did not take effect.
    try:
        wait_for(
            lambda: csaf_file_count(satellite) == expected_count,
            timeout=900,
            delay=15,
            handle_exception=True,
        )
    except TimedOutError:
        raise AssertionError(
            f'CSAF sync did not converge on the mock dataset: expected {expected_count} rows '
            f'in vmaas_db.csaf_file, found {csaf_file_count(satellite)}'
        ) from None
    logger.info(f'CSAF sync complete, vmaas_db.csaf_file holds {expected_count} rows')


@pytest.fixture(scope='module')
def seed_mock_csaf_data(module_target_sat_insights):
    """Seed VMaaS with a minimal CSAF VEX dataset covering only the tested CVEs."""
    satellite = module_target_sat_insights
    cves = required_csaf_cves()

    # `tar --zstd` forks /usr/bin/zstd, which ships in its own RPM and is not part
    # of the Satellite footprint. Install it before anything on the Satellite is
    # modified so a missing prerequisite cannot leave the reposcan quadlet patched.
    if satellite.execute('command -v zstd').status != 0:
        result = satellite.execute('dnf -y install zstd --disableplugin=foreman-protector')
        assert result.status == 0, f'Failed to install zstd: {result.stdout}\n{result.stderr}'

    configure_reposcan_for_mock_csaf(satellite)
    archive = build_mock_csaf_archive(satellite, cves)
    install_mock_csaf_archive(satellite, archive)
    try:
        trigger_csaf_sync(satellite, expected_count=len(cves))
        yield cves
    finally:
        satellite.execute(f'rm -f {IOP_VEX_MANUAL_ARCHIVE}')
        restore = satellite.execute(f'mv -f {REPOSCAN_QUADLET_BACKUP} {REPOSCAN_QUADLET}')
        if restore.status == 0:
            satellite.execute('systemctl daemon-reload')
            satellite.execute(f'systemctl restart {REPOSCAN_SERVICE}')
            logger.info('Restored stock reposcan config')
        else:
            logger.warning(f'Failed to restore {REPOSCAN_QUADLET}: {restore.stderr}')


def trigger_cve_sync(satellite, best_effort=False):
    """Start CVE sync services and wait for each to complete.

    Args:
        satellite: Satellite instance used to run IoP sync services.
        best_effort: If True, ignore service start failures and wait timeouts.

    Note: Timer-based oneshot services (iop-vuln-metadata-download, iop-vex-download)
    may fail when started manually. Use best_effort=True to skip failures.
    """
    for service in (
        'iop-vuln-metadata-download',
        'iop-vex-download',
        'iop-service-vuln-vmaas-sync',
    ):
        result = satellite.execute(f'systemctl start {service}')

        if result.status != 0:
            if best_effort:
                continue  # Skip failed/timed-out services in best_effort mode
            raise AssertionError(f'Failed to start {service}: {result.stderr}')

        # Wait for oneshot service to complete (become inactive)
        try:
            wait_for(
                lambda svc=service: satellite.execute(f'systemctl is-active {svc}').status != 0,
                timeout=300,
                delay=10,
                handle_exception=True,
            )
        except TimedOutError:
            if not best_effort:
                raise


def cleanup_stale_insights_state(client):
    """Clean up stale insights-client state, re-register, and collect data.

    This handles the case where a previous registration left behind
    a stale machine-id that causes insights-client to fail.

    Args:
        client: ContentHost instance to clean up

    Returns:
        Result of the final insights-client command (data collection/upload)
    """
    client.execute('insights-client --unregister')
    client.execute('rm -f /etc/insights-client/machine-id')
    client.execute('rm -f /etc/insights-client/.registered')
    client.execute('insights-client --register')
    # Run insights-client again to collect and upload data after re-registration
    return client.execute('insights-client')


def sync_rhel_content(satellite, organization, rhel_versions):
    """Enable and synchronously sync RHEL repos for the given major versions.

    Syncs the BaseOS and AppStream repositories each pinned vulnerable
    package in ``VULNERABLE_PACKAGES`` can be installed from.

    Args:
        satellite: Satellite instance to enable and sync the repositories on.
        organization: Organization to enable the repositories in.
        rhel_versions: Iterable of RHEL major versions, e.g. ``(9,)``.
    """
    for rhel_ver in rhel_versions:
        for repo_type in ('bos', 'aps'):
            name = f'rhel{rhel_ver}_{repo_type}'
            if name not in REPOS:
                continue
            rh_repo_id = satellite.api_factory.enable_rhrepo_and_fetchid(
                basearch=DEFAULT_ARCHITECTURE,
                org_id=organization.id,
                product=REPOS[name]['product'],
                repo=REPOS[name]['name'],
                reposet=REPOS[name]['reposet'],
                releasever=REPOS[name]['releasever'],
            )

            rh_repo = satellite.api.Repository(id=rh_repo_id).read()
            task = rh_repo.sync(synchronous=False)
            satellite.wait_for_tasks(
                search_query=(f'id = {task["id"]}'),
                poll_timeout=2500,
                must_succeed=False,
            )
            task_status = satellite.api.ForemanTask(id=task['id']).poll()
            assert task_status['result'] == 'success'


def prepare_vulnerable_host(client):
    """Install a pinned vulnerable package on a host and upload the insights archive.

    The package picked per RHEL version from ``VULNERABLE_PACKAGES`` is
    guaranteed to report known CVEs once the Vulnerability Engine evaluates
    the uploaded archive.

    Args:
        client: Content host registered with insights (see ``enable_insights``).

    Returns:
        The same content host instance.
    """
    rhel_ver = client.os_version.major
    vuln_data = VULNERABLE_PACKAGES[rhel_ver]
    assert vuln_data['rpm'], f'No vulnerable package defined for RHEL {rhel_ver}'

    assert (
        client.execute(
            'find /etc/yum.repos.d/ -type f | grep -vF redhat.repo | xargs -I \'{}\' rm \'{}\''
        ).status
        == 0
    )
    update_result = client.execute('dnf -y update')
    if update_result.status != 0:
        # Some RHEL snapshots can have transient dependency resolution conflicts.
        # Retry with safer solver flags to keep fixture setup stable.
        update_result = client.execute('dnf -y update --nobest --allowerasing')
    assert update_result.status == 0, (
        f'Failed to update packages before vulnerability setup: '
        f'{update_result.stdout}\n{update_result.stderr}'
    )
    # Install vulnerable package version for the host's RHEL version
    assert client.execute(f'dnf install -y {vuln_data["rpm"]}').status == 0
    # Run insights-client to report the vulnerabilities to Satellite
    result = client.execute('insights-client')
    if result.status != 0 and 'Machine-id found' in result.stdout:
        result = cleanup_stale_insights_state(client)
    assert result.status == 0, f'insights-client failed: {result.stdout}'
    return client


@pytest.fixture
def vulnerable_rhel_host(rhel_insights_vm):
    """A function-level fixture to prepare a RHEL host with a vulnerable package"""
    return prepare_vulnerable_host(rhel_insights_vm)


@pytest.fixture
def vulnerable_rhel_host_with_recommendations(vulnerable_rhel_host):
    """A fixture to prepare a RHEL host with both vulnerabilities and recommendations.

    Extends vulnerable_rhel_host by adding file permission misconfiguration
    to trigger a recommendation.
    """
    client = vulnerable_rhel_host
    # Add permission misconfiguration to create a recommendation.
    assert client.execute('chmod 777 /etc/shadow').status == 0
    # Run insights-client to report the recommendation to Satellite
    result = client.execute('insights-client')
    assert result.status == 0, f'insights-client failed: {result.stdout}'
    return client


@pytest.fixture(scope='module')
def module_vulnerable_insights_host(
    module_target_sat_insights,
    rhcloud_manifest_org,
    rhcloud_activation_key,
    module_rhel_contenthost,
    seed_mock_csaf_data,
):
    """A module-level fixture providing a vulnerable insights-registered RHEL host.

    Seeds VMaaS with the mock CSAF VEX archive covering only the tested CVEs
    (so the reposcan never falls back to the multi-gigabyte full VEX dataset),
    syncs the RHEL content for the host's version into the manifest
    organization (so the pinned vulnerable package can be installed), starts
    the IoP CVE feed sync services, enables insights on the host, and finally
    installs the vulnerable package and uploads the insights archive for the
    Vulnerability Engine to evaluate. Unlike the function-scoped
    ``vulnerable_rhel_host`` the host is provisioned once per test module.
    """
    satellite = module_target_sat_insights
    client = module_rhel_contenthost
    rhel_ver = client.os_version.major

    sync_rhel_content(satellite, rhcloud_manifest_org, (rhel_ver,))
    # Manually trigger CVE sync and wait for completion.
    trigger_cve_sync(satellite, best_effort=True)
    enable_insights(client, satellite, rhcloud_manifest_org, rhcloud_activation_key)
    return prepare_vulnerable_host(client)
