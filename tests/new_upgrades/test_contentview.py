"""Test for Content View related Upgrade Scenario's

:Requirement: UpgradedSatellite

:CaseAutomation: Automated

:CaseComponent: ContentViews

:Team: Artemis

:CaseImportance: High

"""

from box import Box
from fauxfactory import gen_alpha
import pytest

from robottelo.config import settings
from robottelo.constants import RPM_TO_UPLOAD, DataFile
from robottelo.utils.shared_resource import SharedResource


@pytest.fixture
def cv_upgrade_setup(content_upgrade_shared_satellite, upgrade_action):
    """Pre-upgrade scenario that creates content-view with various repositories.

    :id: preupgrade-a4ebbfa1-106a-4962-9c7c-082833879ae8

    :steps:
        1. Create custom repositories of yum and file type.
        2. Create content-view.
        3. Add yum and file repositories in the content view.
        4. Publish the content-view.

    :expectedresults: Content-view created with various repositories.
    """
    target_sat = content_upgrade_shared_satellite
    with SharedResource(target_sat.hostname, upgrade_action, target_sat=target_sat) as sat_upgrade:
        test_data = Box(
            {
                'target_sat': target_sat,
                'cv': None,
                'org': None,
                'product': None,
                'yum_repo': None,
                'file_repo': None,
            }
        )
        test_name = f'cv_upgrade_{gen_alpha()}'  # unique name for the test
        org = target_sat.api.Organization(name=f'{test_name}_org').create()
        test_data.org = org
        product = target_sat.api.Product(organization=org, name=f'{test_name}_prod').create()
        test_data.product = product
        yum_repository = target_sat.api.Repository(
            product=product,
            name=f'{test_name}_yum_repo',
            url=settings.repos.yum_1.url,
            content_type='yum',
        ).create()
        test_data.yum_repo = yum_repository
        target_sat.api.Repository.sync(yum_repository)
        file_repository = target_sat.api.Repository(
            product=product, name=f'{test_name}_file_repo', content_type='file'
        ).create()
        test_data.file_repo = file_repository
        remote_file_path = f'/tmp/{RPM_TO_UPLOAD}'
        target_sat.put(DataFile.RPM_TO_UPLOAD, remote_file_path)
        file_repository.upload_content(files={'content': DataFile.RPM_TO_UPLOAD.read_bytes()})
        assert 'content' in file_repository.files()['results'][0]['name']
        cv = target_sat.publish_content_view(org, [yum_repository, file_repository], test_name)
        assert len(cv.read_json()['versions']) == 1
        test_data.cv = cv
        sat_upgrade.ready()
        target_sat._session = None
        yield test_data


@pytest.mark.content_upgrades
def test_cv_upgrade_scenario(cv_upgrade_setup):
    """After upgrade, the existing content-view(created before upgrade) should be updated.

    :id: postupgrade-a4ebbfa1-106a-4962-9c7c-082833879ae8

    :steps:
        1. Check yum and file repository which was added in CV before upgrade.
        2. Check the content view which was was created before upgrade.
        3. Remove yum repository from existing CV.
        4. Create new yum repository in existing CV.
        5. Publish content-view

    :expectedresults: After upgrade,
        1. All the repositories should be intact.
        2. Content view created before upgrade should be intact.
        3. The new repository should be added/updated to the CV.

    """
    target_sat = cv_upgrade_setup.target_sat
    org = target_sat.api.Organization().search(
        query={'search': f'name="{cv_upgrade_setup.org.name}"'}
    )[0]
    product = target_sat.api.Product(organization=org.id).search(
        query={'search': f'name="{cv_upgrade_setup.product.name}"'}
    )[0]
    cv = target_sat.api.ContentView(organization=org.id).search(
        query={'search': f'name="{cv_upgrade_setup.cv.name}"'}
    )[0]
    target_sat.api.Repository(organization=org.id).search(
        query={'search': f'name="{cv_upgrade_setup.yum_repo.name}"'}
    )[0]
    target_sat.api.Repository(organization=org.id).search(
        query={'search': f'name="{cv_upgrade_setup.file_repo.name}"'}
    )[0]
    cv.repository = []
    cv.update(['repository'])
    assert len(cv.read_json()['repositories']) == 0

    yum_repository2 = target_sat.api.Repository(
        product=product,
        name='cv_upgrade_yum_repos2',
        url=settings.repos.yum_2.url,
        content_type='yum',
    ).create()
    yum_repository2.sync()
    cv.repository = [yum_repository2]
    cv.update(['repository'])
    assert cv.read_json()['repositories'][0]['name'] == yum_repository2.name

    cv.publish()
    assert len(cv.read_json()['versions']) == 2
    content_view_json = cv.read_json()['environments'][0]
    cv.delete_from_environment(content_view_json['id'])
    assert len(cv.read_json()['environments']) == 0


@pytest.fixture
def cv_incremental_upgrade_setup(content_upgrade_shared_satellite, upgrade_action):
    """Publish a content view and stage a second RPM before the upgrade.

    :id: preupgrade-c86d9c52-d04b-4669-926f-fd63fa3c0dfb

    :steps:
        1. Create a custom Yum repository and upload the first RPM.
        2. Publish the repository in an unfiltered content view and record the RPM's package ID.
        3. Upload the second RPM to the Library repository.

    :expectedresults: The published content view contains the first RPM, and the second RPM
        is available in Library for the incremental update after the upgrade.
    """
    target_sat = content_upgrade_shared_satellite
    with SharedResource(target_sat.hostname, upgrade_action, target_sat=target_sat) as sat_upgrade:
        test_name = f'cv_incremental_upgrade_{gen_alpha()}'
        org = target_sat.api.Organization(name=f'{test_name}_org').create()
        product = target_sat.api.Product(organization=org, name=f'{test_name}_prod').create()
        repo = target_sat.api.Repository(
            product=product,
            name=f'{test_name}_yum_repo',
            content_type='yum',
        ).create()
        with DataFile.FAKE_3_YUM_REPO_RPMS_ANT.open('rb') as rpm:
            repo.upload_content(files={'content': rpm})

        cv = target_sat.publish_content_view(org, repo)
        version_id = cv.version[0].id
        original_package_ids = {
            package.id
            for package in target_sat.api.Package().search(
                query={'content_view_version_id': version_id}
            )
        }
        assert len(original_package_ids) == 1

        with DataFile.RPM_TO_UPLOAD.open('rb') as rpm:
            repo.upload_content(files={'content': rpm})

        test_data = Box(
            target_sat=target_sat,
            repo_id=repo.id,
            cv_id=cv.id,
            version_id=version_id,
            library_id=org.library.id,
            original_package_ids=original_package_ids,
        )
        sat_upgrade.ready()
        target_sat._session = None
        yield test_data


@pytest.mark.content_upgrades
def test_positive_incremental_update_after_upgrade(cv_incremental_upgrade_setup):
    """Preserve the original RPM when incrementally updating a pre-upgrade content view.

    :id: postupgrade-c86d9c52-d04b-4669-926f-fd63fa3c0dfb

    :steps:
        1. Upload an RPM to a custom Yum repository and publish an unfiltered content view.
        2. Upload a second RPM to the Library repository.
        3. Upgrade Satellite.
        4. Incrementally update the pre-upgrade content view version with the second RPM.

    :expectedresults: Version 1.1 of the content view contains both RPMs.
    """
    setup = cv_incremental_upgrade_setup
    target_sat = setup.target_sat
    repo = target_sat.api.Repository(id=setup.repo_id)

    library_packages = target_sat.api.Package(repository=repo).search()
    library_package_ids = {package.id for package in library_packages}
    added_package_ids = library_package_ids - setup.original_package_ids
    assert len(added_package_ids) == 1

    task = target_sat.api.ContentViewVersion().incremental_update(
        data={
            'content_view_version_environments': [
                {
                    'content_view_version_id': setup.version_id,
                    'environment_ids': [setup.library_id],
                }
            ],
            'add_content': {'package_ids': sorted(added_package_ids)},
            'resolve_dependencies': False,
        }
    )
    assert task['result'] == 'success'

    cv = target_sat.api.ContentView(id=setup.cv_id).read()
    (updated_version,) = [version for version in cv.version if version.id != setup.version_id]
    assert updated_version.read().version == '1.1'
    updated_package_ids = {
        package.id
        for package in target_sat.api.Package().search(
            query={'content_view_version_id': updated_version.id}
        )
    }
    assert updated_package_ids == setup.original_package_ids | added_package_ids, (
        'The incremental version must contain the original RPM and the newly added RPM'
    )
