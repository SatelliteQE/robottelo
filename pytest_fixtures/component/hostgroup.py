# Hostgroup Fixtures
from box import Box
from packaging.version import Version
import pytest
from requests.exceptions import HTTPError

from robottelo import constants
from robottelo.logging import logger


@pytest.fixture(scope='module')
def module_hostgroup(module_target_sat):
    return module_target_sat.api.HostGroup().create()


@pytest.fixture(scope='module')
def module_hostgroup_with_org_loc(module_target_sat, module_org, module_location):
    return module_target_sat.api.HostGroup(
        organization=[module_org], location=[module_location]
    ).create()


@pytest.fixture(scope='module')
def module_ks_content(request, module_target_sat, module_sca_manifest_org):
    """Set up kickstart content for nested host group inheritance tests.

    Enables and syncs a RHEL BaseOS kickstart repository, builds a content view that
    contains it, publishes and promotes that content view into a new lifecycle
    environment, and resolves the matching operating system, architecture and the
    default (Pulpcore) content source smart proxy.

    :return: Box with org, lce, cv, cvenv_id, ksrepo, os, os_title, arch and content_source.
    """
    sat = module_target_sat
    org = module_sca_manifest_org
    created = {}

    @request.addfinalizer
    def _teardown():
        """Best-effort cleanup for resources created by this fixture.

        Registered via ``request.addfinalizer`` so it runs even if fixture
        setup raises partway through (e.g. sync failure, promote timeout) —
        resources created so far are still cleaned up.
        """
        lce = created.get('lce')
        cv = created.get('cv')

        if lce is not None:
            try:
                for hg in sat.api.HostGroup().search(
                    query={'search': f'lifecycle_environment = {lce.name}'}
                ):
                    try:
                        hg.delete()
                    except HTTPError:
                        logger.exception('Failed to delete hostgroup in teardown')
            except HTTPError:
                logger.exception('Failed to search hostgroups in teardown')

        if cv is not None:
            try:
                for version in cv.read().version:
                    try:
                        version.delete()
                    except HTTPError:
                        logger.exception('Failed to delete content view version in teardown')
            except HTTPError:
                logger.exception('Failed to read content view version list in teardown')

        if cv is not None:
            try:
                cv.delete()
            except HTTPError:
                logger.exception('Failed to delete content view in teardown')
        if lce is not None:
            try:
                lce.delete()
            except HTTPError:
                logger.exception('Failed to delete lifecycle environment in teardown')

    ks = constants.REPOS['kickstart']['rhel9_bos']
    # Enable and sync the RHEL BaseOS kickstart repository
    repo_id = sat.api_factory.enable_rhrepo_and_fetchid(
        basearch=constants.DEFAULT_ARCHITECTURE,
        org_id=org.id,
        product=ks['product'],
        repo=ks['name'],
        reposet=ks['reposet'],
        releasever=ks['version'],
    )
    ksrepo = sat.api.Repository(id=repo_id).read()
    ksrepo.sync(timeout=2500)
    # Content view containing the kickstart repository
    cv = sat.api.ContentView(organization=org, repository=[ksrepo]).create()
    created['cv'] = cv
    cv.publish()
    cv = cv.read()
    # Lifecycle environment the content view is promoted into
    lce = sat.api.LifecycleEnvironment(organization=org).create()
    created['lce'] = lce
    cv.version[-1].read().promote(data={'environment_ids': lce.id, 'force': False})
    # Content view environment id — used by the 6.20+ / stream builds to
    # attach a hostgroup to a promoted CV in one call. Inlined here (instead of
    # an api_factory helper) so this fixture works on all Satellite releases.
    cvenv_resp = sat.api.ContentViewEnvironment().list_content_view_environments(
        params={'content_view_id': cv.id, 'lifecycle_environment_id': lce.id}
    )
    cvenv_id = cvenv_resp['results'][0]['id']
    # Operating system and architecture compatible with the kickstart repository
    rhel_xy = Version(ks['version'])
    arch = (
        sat.api.Architecture()
        .search(query={'search': f'name={constants.DEFAULT_ARCHITECTURE}'})[0]
        .read()
    )
    os = (
        sat.api.OperatingSystem()
        .search(
            query={'search': f'family=Redhat and major={rhel_xy.major} and minor={rhel_xy.minor}'}
        )[0]
        .read()
    )
    content_source = sat.get_default_smart_proxy()
    return Box(
        org=org,
        lce=lce,
        cv=cv,
        cvenv_id=cvenv_id,
        ksrepo=ksrepo,
        os=os,
        os_title=os.title,
        arch=arch,
        content_source=content_source,
    )


@pytest.fixture(scope='class')
def class_hostgroup(class_target_sat, class_org, class_location):
    """Create a hostgroup linked to specific org and location created at the class scope"""
    hostgroup = class_target_sat.api.HostGroup(
        organization=[class_org], location=[class_location]
    ).create()
    yield hostgroup
    try:
        hostgroup.delete()
    except HTTPError:
        logger.exception('Exception while deleting class scope hostgroup entity in teardown')
