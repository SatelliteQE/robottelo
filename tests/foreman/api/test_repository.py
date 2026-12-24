"""Unit tests for the ``repositories`` paths.

:Requirement: Repository

:CaseAutomation: Automated

:CaseComponent: Repositories

:team: Phoenix

:CaseImportance: High

"""

import random
import re
from string import punctuation
import tempfile
import time
from urllib.parse import urljoin, urlparse, urlunparse

from fauxfactory import gen_string
from nailgun import client
from nailgun.entity_mixins import TaskFailedError
import pytest
from requests.exceptions import HTTPError
from wait_for import wait_for

from robottelo import constants
from robottelo.config import settings
from robottelo.constants import (
    CONTAINER_MANIFEST_LABELS,
    LABELLED_REPOS,
    SUPPORTED_REPO_CHECKSUMS,
    DataFile,
    repos as repo_constants,
)
from robottelo.content_info import get_repo_files_by_url, get_repo_files_urls_by_url
from robottelo.logging import logger
from robottelo.utils import datafactory
from robottelo.utils.datafactory import parametrized


@pytest.fixture
def repo_options(request, module_org, module_product):
    """Return the options that were passed as indirect parameters."""
    options = getattr(request, 'param', {}).copy()
    options['organization'] = module_org
    options['product'] = module_product
    return options


@pytest.fixture
def repo_options_custom_product(request, module_org, module_target_sat):
    """Return the options that were passed as indirect parameters."""
    options = getattr(request, 'param', {}).copy()
    options['organization'] = module_org
    options['product'] = module_target_sat.api.Product(organization=module_org).create()
    return options


@pytest.fixture
def repo(repo_options, target_sat):
    """Create a new repository."""
    repo = target_sat.api.Repository(**repo_options).create()
    target_sat.wait_for_tasks(
        search_query='Actions::Katello::Repository::MetadataGenerate'
        f' and resource_id = {repo.id}'
        ' and resource_type = Katello::Repository',
        max_tries=6,
        search_rate=10,
    )
    return repo


class TestRepository:
    """Tests for ``katello/api/v2/repositories``."""

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {id: {'name': name} for id, name in datafactory.valid_data_list().items()}
        ),
        indirect=True,
    )
    def test_positive_create_with_name(self, repo_options, repo):
        """Create a repository with valid name.

        :id: 159f7296-55d2-4360-948f-c24e7d75b962

        :parametrized: yes

        :expectedresults: A repository is created with the given name.

        :CaseImportance: Critical
        """
        assert repo_options['name'] == repo.name

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized([{'label': label} for label in datafactory.valid_labels_list()]),
        indirect=True,
    )
    def test_positive_create_with_label(self, repo_options, repo):
        """Create a repository providing label which is different from its name

        :id: 3be1b3fa-0e17-416f-97f0-858709e6b1da

        :parametrized: yes

        :expectedresults: A repository is created with expected label.

        :CaseImportance: Critical
        """
        assert repo.label == repo_options['label']
        assert repo.name != repo_options['label']

    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized([{'content_type': 'yum', 'url': settings.repos.yum_2.url}]),
        indirect=True,
    )
    def test_positive_create_yum(self, repo_options, repo):
        """Create yum repository.

        :id: 7bac7f45-0fb3-4443-bb3b-cee72248ca5d

        :parametrized: yes

        :expectedresults: A repository is created and has yum type.

        :CaseImportance: Critical
        """
        for k in 'content_type', 'url':
            assert getattr(repo, k) == repo_options[k]

    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            [
                {
                    'content_type': 'yum',
                    'url': repo_constants.FAKE_5_YUM_REPO,
                    'upstream_username': creds['login'],
                    'upstream_password': creds['pass'],
                }
                for creds in datafactory.valid_http_credentials()
                if creds['http_valid']
            ]
        ),
        indirect=True,
    )
    def test_positive_create_with_auth_yum_repo(self, repo_options, repo):
        """Create yum repository with basic HTTP authentication

        :id: 1b17fe37-cdbf-4a79-9b0d-6813ea502754

        :parametrized: yes

        :expectedresults: yum repository is created

        :CaseImportance: Critical
        """
        for k in 'content_type', 'url':
            assert getattr(repo, k) == repo_options[k]

    @pytest.mark.upgrade
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            [
                {'content_type': 'yum', 'download_policy': policy}
                for policy in constants.DOWNLOAD_POLICIES
            ]
        ),
        indirect=True,
    )
    def test_positive_create_with_download_policy(self, repo_options, repo):
        """Create YUM repositories with available download policies

        :id: 5e5479c4-904d-4892-bc43-6f81fa3813f8

        :parametrized: yes

        :expectedresults: YUM repository with a download policy is created

        :CaseImportance: Critical
        """
        assert repo.download_policy == repo_options['download_policy']

    @pytest.mark.parametrize(
        'repo_options', **datafactory.parametrized([{'content_type': 'yum'}]), indirect=True
    )
    def test_positive_create_with_default_download_policy(self, repo, target_sat):
        """Verify if the default download policy is assigned
        when creating a YUM repo without `download_policy` field

        :id: 54108f30-d73e-46d3-ae56-cda28678e7e9

        :parametrized: yes

        :expectedresults: YUM repository with a default download policy

        :CaseImportance: Critical
        """

        default_dl_policy = target_sat.api.Setting().search(
            query={'search': 'name=default_download_policy'}
        )
        assert default_dl_policy
        assert repo.download_policy == default_dl_policy[0].value

    @pytest.mark.parametrize(
        'repo_options',
        [
            {'content_type': content_type}
            for content_type in ['yum', 'docker', 'ansible_collection', 'file']
        ],
        indirect=True,
    )
    def test_positive_create_with_default_mirroring_policy(self, repo, target_sat):
        """
        Verify if the default mirroring policy is assigned
        when creating a container repo without `download_policy` field

        :id: 5022b574-0af1-4dd9-9681-ae1fcd5cc583

        :parametrized: yes

        :expectedresults: Container repository with a default non yum mirroring policy
        """
        setting = (
            'default_yum_mirroring_policy'
            if repo.content_type == 'yum'
            else 'default_non_yum_mirroring_policy'
        )
        default_policy = target_sat.api.Setting().search(query={'search': f'name={setting}'})
        assert default_policy
        assert repo.mirroring_policy == default_policy[0].value

    @pytest.mark.parametrize(
        'repo_options', **datafactory.parametrized([{'content_type': 'yum'}]), indirect=True
    )
    def test_positive_create_immediate_update_to_on_demand(self, repo):
        """Update `immediate` download policy to `on_demand`
        for a newly created YUM repository

        :id: 8a70de9b-4663-4251-b91e-d3618ee7ef84

        :parametrized: yes

        :expectedresults: immediate download policy is updated to on_demand

        :CaseImportance: Critical

        :BZ: 1732056, 2042473
        """
        assert repo.download_policy == 'immediate'

        # Update repo 'download_policy' to 'on_demand'
        repo.download_policy = 'on_demand'
        repo = repo.update(['download_policy'])
        assert repo.download_policy == 'on_demand'

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized([{'content_type': 'yum', 'download_policy': 'on_demand'}]),
        indirect=True,
    )
    def test_positive_create_on_demand_update_to_immediate(self, repo):
        """Update `on_demand` download policy to `immediate`
        for a newly created YUM repository

        :id: 589ff7bb-4251-4218-bb90-4e63c9baf702

        :parametrized: yes

        :expectedresults: on_demand download policy is updated to immediate

        :CaseImportance: Critical
        """
        repo.download_policy = 'immediate'
        repo = repo.update(['download_policy'])
        assert repo.download_policy == 'immediate'

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                checksum_type: {'checksum_type': checksum_type, 'download_policy': 'immediate'}
                for checksum_type in SUPPORTED_REPO_CHECKSUMS
            }
        ),
        indirect=True,
    )
    def test_positive_create_checksum(self, repo_options, repo):
        """Create a repository with valid checksum type.

        :id: c3678878-758a-4501-a038-a59503fee453

        :parametrized: yes

        :expectedresults: A repository is created and has expected checksum
            type.

        :CaseImportance: Critical
        """
        assert repo.checksum_type == repo_options['checksum_type']

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized([{'unprotected': unprotected} for unprotected in (True, False)]),
        indirect=True,
    )
    def test_positive_create_unprotected(self, repo_options, repo):
        """Create a repository with valid unprotected flag values.

        :id: 38f78733-6a72-4bf5-912a-cfc51658f80c

        :parametrized: yes

        :expectedresults: A repository is created and has expected unprotected
            flag state.

        :CaseImportance: Critical
        """
        assert repo.unprotected == repo_options['unprotected']

    def test_positive_create_with_gpg(self, module_org, module_product, module_target_sat):
        """Create a repository and provide a GPG key ID.

        :id: 023cf84b-74f3-4e63-a9d7-10afee6c1990

        :expectedresults: A repository is created with the given GPG key ID.

        """
        gpg_key = module_target_sat.api.GPGKey(
            organization=module_org,
            content=DataFile.VALID_GPG_KEY_FILE.read_text(),
        ).create()
        repo = module_target_sat.api.Repository(product=module_product, gpg_key=gpg_key).create()
        # Verify that the given GPG key ID is used.
        assert repo.gpg_key.id == gpg_key.id

    def test_positive_create_same_name_different_orgs(self, repo, target_sat):
        """Create two repos with the same name in two different organizations.

        :id: bd1bd7e3-e393-44c8-a6d0-42edade40f60

        :expectedresults: The two repositories are successfully created and
            have given name.

        """
        org_2 = target_sat.api.Organization().create()
        product_2 = target_sat.api.Product(organization=org_2).create()
        repo_2 = target_sat.api.Repository(product=product_2, name=repo.name).create()
        assert repo_2.name == repo.name

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized([{'name': name} for name in datafactory.invalid_values_list()]),
        indirect=True,
    )
    def test_negative_create_name(self, repo_options, target_sat):
        """Attempt to create repository with invalid names only.

        :id: 24947c92-3415-43df-add6-d6eb38afd8a3

        :parametrized: yes

        :expectedresults: A repository is not created and error is raised.

        :CaseImportance: Critical
        """
        with pytest.raises(HTTPError):
            target_sat.api.Repository(**repo_options).create()

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {id: {'name': name} for id, name in datafactory.valid_data_list().items()}
        ),
        indirect=True,
    )
    def test_negative_create_with_same_name(self, repo_options, repo, target_sat):
        """Attempt to create a repository providing a name of already existent
        entity

        :id: 0493dfc4-0043-4682-b339-ce61da7d48ae

        :parametrized: yes

        :expectedresults: Second repository is not created

        :CaseImportance: Critical
        """
        with pytest.raises(HTTPError):
            target_sat.api.Repository(**repo_options).create()

    def test_negative_create_label(self, module_product, module_target_sat):
        """Attempt to create repository with invalid label.

        :id: f646ae84-2660-41bd-9883-331285fa1c9a

        :expectedresults: A repository is not created and error is raised.

        :CaseImportance: Critical
        """
        with pytest.raises(HTTPError):
            module_target_sat.api.Repository(
                product=module_product, label=gen_string('utf8')
            ).create()

    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized([{'url': url} for url in (datafactory.invalid_url_list())]),
        indirect=True,
    )
    def test_negative_create_url_with_invalid_and_special_characters(
        self, repo_options, target_sat
    ):
        """Attempt to create repository with invalid url and special character.

        :id: c0fb2079-78c9-4e8b-86ba-44d290c9f803

        :parametrized: yes

        :expectedresults: A repository is not created and error is raised.

        :CaseImportance: Critical
        """
        with pytest.raises(HTTPError):
            target_sat.api.Repository(**repo_options).create()

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            [{'content_type': 'yum', 'download_policy': gen_string('alpha', 5)}]
        ),
        indirect=True,
    )
    def test_negative_create_with_invalid_download_policy(self, repo_options, target_sat):
        """Verify that YUM repository cannot be created with invalid
        download policy

        :id: c39bf33a-26f6-411b-8658-eab1bb40ef84

        :parametrized: yes

        :expectedresults: YUM repository is not created with invalid download
            policy

        :CaseImportance: Critical
        """
        with pytest.raises(HTTPError):
            target_sat.api.Repository(**repo_options).create()

    @pytest.mark.parametrize(
        'repo_options', **datafactory.parametrized([{'content_type': 'yum'}]), indirect=True
    )
    def test_negative_update_to_invalid_download_policy(self, repo, target_sat):
        """Verify that YUM repository cannot be updated to invalid
        download policy

        :id: 24d36e79-855e-4832-a136-30cbd144de44

        :parametrized: yes

        :expectedresults: YUM repository is not updated to invalid download
            policy

        :CaseImportance: Critical
        """
        repo.download_policy = gen_string('alpha', 5)
        with pytest.raises(HTTPError):
            repo.update(['download_policy'])

    @pytest.mark.parametrize(
        'repo_options',
        [
            {'content_type': content_type, 'download_policy': 'on_demand'}
            for content_type in constants.REPO_TYPE
            if content_type not in ['yum', 'docker', 'deb', 'file', 'python']
        ],
        indirect=True,
        ids=lambda x: x['content_type'],
    )
    def test_negative_create_repos_with_download_policy(self, repo_options, target_sat):
        """Verify that repositories not supporting download policy cannot be created with one

        :id: 8a59cb31-164d-49df-b3c6-9b90634919ce

        :parametrized: yes

        :expectedresults: Repositories that do not support download policy are not created with
            on_demand download policy. The API returns HTTP 422 with a download_policy
            validation error for the requested content type.

        :CaseImportance: Critical
        """
        with pytest.raises(HTTPError) as error:
            target_sat.api.Repository(**repo_options).create()
        assert error.value.response.status_code == 422
        expected_error = (
            f'Cannot set attribute download_policy for content type {repo_options["content_type"]}'
        )
        assert expected_error in error.value.response.text

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {'invalid_type': {'checksum_type': gen_string('alpha'), 'download_policy': 'immediate'}}
        ),
        indirect=True,
    )
    def test_negative_create_checksum(self, repo_options, target_sat):
        """Attempt to create repository with invalid checksum type.

        :id: c49a3c49-110d-4b74-ae14-5c9494a4541c

        :parametrized: yes

        :expectedresults: A repository is not created and error is raised.

        :CaseImportance: Critical
        """
        with pytest.raises(HTTPError):
            target_sat.api.Repository(**repo_options).create()

    @pytest.mark.parametrize(
        'repo_options',
        [
            {'checksum_type': checksum_type, 'download_policy': 'on_demand'}
            for checksum_type in SUPPORTED_REPO_CHECKSUMS
        ],
        ids=SUPPORTED_REPO_CHECKSUMS,
        indirect=True,
    )
    def test_negative_create_checksum_with_on_demand_policy(self, repo_options, target_sat):
        """Attempt to create repository with checksum and on_demand policy.

        :id: de8b157c-ed62-454b-94eb-22659ce1158e

        :parametrized: yes

        :expectedresults: A repository is not created and error is raised.

        :CaseImportance: Critical
        """
        with pytest.raises(HTTPError):
            target_sat.api.Repository(**repo_options).create()

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                checksum_type: {'checksum_type': checksum_type, 'download_policy': 'immediate'}
                for checksum_type in SUPPORTED_REPO_CHECKSUMS
            }
        ),
        indirect=True,
    )
    def test_positive_update_checksum_with_on_demand_policy(self, repo):
        """Attempt to update the download policy to on_demand on a repository with checksum type.

        :id: 5bfaef4f-de66-42a0-8419-b86d00ffde6f

        :parametrized: yes

        :expectedresults: The download policy is updated and checksum type is reset.

        :CaseImportance: Critical
        """
        repo.download_policy = 'on_demand'
        repo = repo.update(['download_policy'])
        assert repo.download_policy == 'on_demand', 'Download policy was not updated'
        assert not repo.checksum_type, 'Checksum type was not reset to Default'

    @pytest.mark.parametrize('name', **datafactory.parametrized(datafactory.valid_data_list()))
    def test_positive_update_name(self, repo, name):
        """Update repository name to another valid name.

        :id: 1b428129-7cf9-449b-9e3b-74360c5f9eca

        :parametrized: yes

        :expectedresults: The repository name can be updated.

        :CaseImportance: Critical
        """
        repo.name = name
        repo = repo.update(['name'])
        assert repo.name == name

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                checksum_type: {'checksum_type': checksum_type, 'download_policy': 'immediate'}
                for checksum_type in SUPPORTED_REPO_CHECKSUMS
            }
        ),
        indirect=True,
    )
    def test_positive_update_checksum(self, repo_options, repo):
        """Update repository checksum type to another valid one.

        :id: 205e6e59-33c6-4a58-9245-1cac3a4f550a

        :parametrized: yes

        :expectedresults: The repository checksum type can be updated.

        :CaseImportance: Critical
        """
        updated_checksum = random.choice(
            [cs for cs in SUPPORTED_REPO_CHECKSUMS if cs != repo_options['checksum_type']]
        )
        repo.checksum_type = updated_checksum
        repo = repo.update(['checksum_type'])
        assert repo.checksum_type == updated_checksum

    @pytest.mark.parametrize(
        'repo_options', [{'unprotected': False}], ids=['protected'], indirect=True
    )
    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    def test_positive_update_repo_url_and_unprotected_flag(self, repo):
        """Update repository url and unprotected flag to another valid one.

        :id: 45ddfea2-ba37-45b8-95bb-9e92b8a3a946

        :parametrized: yes

        :expectedresults: The repository url and unprotected flag can be updated.

        :CaseImportance: Critical
        """
        # Update repo url
        repo.url = settings.repos.yum_2.url
        repo = repo.update(['url'])
        assert repo.url == settings.repos.yum_2.url

        # Update repo unprotected flag
        assert repo.unprotected is False
        repo.unprotected = True
        repo = repo.update(['unprotected'])
        assert repo.unprotected is True

    def test_positive_update_gpg(self, module_org, module_product, module_target_sat):
        """Create a repository and update its GPGKey

        :id: 0e9319dc-c922-4ecf-9f83-d221cfdf54c2

        :expectedresults: The updated repository points to a new GPG key.

        """
        # Create a repo and make it point to a GPG key.
        gpg_key_1 = module_target_sat.api.GPGKey(
            organization=module_org,
            content=DataFile.VALID_GPG_KEY_FILE.read_text(),
        ).create()
        repo = module_target_sat.api.Repository(product=module_product, gpg_key=gpg_key_1).create()

        # Update the repo and make it point to a new GPG key.
        gpg_key_2 = module_target_sat.api.GPGKey(
            organization=module_org,
            content=DataFile.VALID_GPG_KEY_BETA_FILE.read_text(),
        ).create()

        repo.gpg_key = gpg_key_2
        repo = repo.update(['gpg_key'])
        assert repo.gpg_key.id == gpg_key_2.id

    @pytest.mark.upgrade
    def test_positive_upload_delete_srpm(self, repo, target_sat):
        """Create a repository and upload, delete SRPM contents.

        :id: e091a725-048f-44ca-90cc-c016c450ced9

        :expectedresults: The repository's contents include one SRPM and delete after that.

        :CaseImportance: Critical

        :customerscenario: true

        :BZ: 1378442
        """
        # upload srpm
        target_sat.api.ContentUpload(repository=repo).upload(
            filepath=DataFile.SRPM_TO_UPLOAD,
            content_type='srpm',
        )
        assert repo.read().content_counts['srpm'] == 1
        srpm_detail = target_sat.api.Srpms().search(query={'repository_id': repo.id})
        assert len(srpm_detail) == 1

        # Delete srpm
        repo.remove_content(data={'ids': [srpm_detail[0].id], 'content_type': 'srpm'})
        assert repo.read().content_counts['srpm'] == 0

    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        [{'content_type': 'yum', 'url': settings.repos.yum_2.url}],
        ids=['yum_fake_2'],
        indirect=True,
    )
    def test_positive_remove_contents(self, repo, target_sat):
        """Synchronize a repository and remove rpm content.

        :id: f686b74b-7ee9-4806-b999-bc05ffe61a9d

        :parametrized: yes

        :expectedresults: The repository's content is removed and content count
            shows zero packages

        :BZ: 1459845

        :CaseImportance: Critical
        """
        repo.sync()
        assert repo.read().content_counts['rpm'] >= 1
        # Find repo packages and remove them
        packages = target_sat.api.Package(repository=repo).search(query={'per_page': '1000'})
        repo.remove_content(data={'ids': [package.id for package in packages]})
        assert repo.read().content_counts['rpm'] == 0

    @pytest.mark.parametrize('name', **datafactory.parametrized(datafactory.invalid_values_list()))
    def test_negative_update_name(self, repo, name):
        """Attempt to update repository name to invalid one

        :id: 6f2f41a4-d871-4b91-87b1-a5a401c4aa69

        :parametrized: yes

        :expectedresults: Repository is not updated

        :CaseImportance: Critical
        """
        repo.name = name
        with pytest.raises(HTTPError):
            repo.update(['name'])

    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'url',
        **datafactory.parametrized([f'http://{gen_string("alpha")}{punctuation}.com']),
    )
    def test_negative_update_url_with_special_characters(self, repo, url):
        """Verify that repository URL cannot be updated to contain
        the forbidden characters

        :id: 47530b1c-e964-402a-a633-c81583fb5b98

        :parametrized: yes

        :expectedresults: Repository url not updated

        :CaseImportance: Critical
        """
        repo.url = url
        with pytest.raises(HTTPError):
            repo.update(['url'])

    def test_positive_synchronize(self, repo):
        """Create a repo and sync it.

        :id: 03beb469-570d-4109-b447-9c4c0b849266

        :expectedresults: The repo has at least one RPM.

        """
        repo.sync()
        assert repo.read().content_counts['rpm'] >= 1

    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            [
                {
                    'content_type': 'yum',
                    'url': repo_constants.FAKE_5_YUM_REPO,
                    'upstream_username': creds['login'],
                    'upstream_password': creds['pass'],
                }
                for creds in datafactory.valid_http_credentials()
                if creds['http_valid']
            ]
        ),
        indirect=True,
    )
    def test_positive_synchronize_auth_yum_repo(self, repo):
        """Check if secured repository can be created and synced

        :id: bc44881c-e13f-45a9-90c2-5b18c7b25454

        :parametrized: yes

        :expectedresults: Repository is created and synced

        """
        # Verify that repo is not yet synced
        assert repo.content_counts['rpm'] == 0
        # Synchronize it
        repo.sync()
        # Verify it has finished
        assert repo.read().content_counts['rpm'] >= 1

    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            [
                {
                    'content_type': 'yum',
                    'url': repo_constants.FAKE_5_YUM_REPO,
                    'upstream_username': creds['login'],
                    'upstream_password': creds['pass'],
                }
                for creds in datafactory.valid_http_credentials()
                if not creds['http_valid'] and creds.get('yum_compatible')
            ]
        ),
        indirect=True,
    )
    def test_negative_synchronize_auth_yum_repo(self, repo):
        """Check if secured repo fails to synchronize with invalid credentials

        :id: 88361168-69b5-4239-819a-889e316e28dc

        :parametrized: yes

        :expectedresults: Repository is created but synchronization fails

        """
        with pytest.raises(TaskFailedError):
            repo.sync()

    def test_positive_recover_from_failed_yum_sync(
        self, function_org, function_product, request, target_sat
    ):
        """Keep promoted RPM content available when an upstream sync fails.

        :id: 0b2e00b0-6d96-4897-be77-9e8c31e9e635

        :steps:
            1. Sync a custom YUM repository, then publish and promote its content view.
            2. Change the upstream URL to a missing repository and sync again.
            3. Check the sync error and the previously synced and promoted content.
            4. Restore the original URL and sync the same repository again.

        :expectedresults: The missing upstream metadata causes the sync to fail.
            Library packages and the promoted repository's metadata and RPM remain
            available. Sync succeeds again after restoring the upstream URL.
        """
        # Removing this test's organization also removes its content and environments.
        request.addfinalizer(function_org.delete)
        api = target_sat.api
        source_url = repo_constants.CUSTOM_RPM_REPO
        repo = api.Repository(
            product=function_product, url=source_url, download_policy='immediate', unprotected=True
        ).create()
        target_sat.wait_for_tasks(
            search_query='Actions::Katello::Repository::MetadataGenerate'
            f' and resource_id = {repo.id}'
            ' and resource_type = Katello::Repository',
            max_tries=6,
            search_rate=10,
        )
        repo.sync()

        def library_package_ids():
            return {
                package.id
                for package in api.Package(repository=repo).search(query={'per_page': 1000})
            }

        packages_before_sync = library_package_ids()
        assert packages_before_sync, 'The initial sync must import RPMs'

        cv = api.ContentView(organization=function_org, repository=[repo]).create()
        cv.publish()
        (version,) = cv.read().version
        environment = api.LifecycleEnvironment(organization=function_org).create()
        version.promote(data={'environment_ids': [environment.id]})
        promoted_repos = api.Repository().search_json(
            query={
                'organization_id': function_org.id,
                'environment_id': environment.id,
                'content_view_id': cv.id,
            }
        )['results']
        (promoted_repo,) = [
            candidate for candidate in promoted_repos if candidate['library_instance_id'] == repo.id
        ]
        promoted_url = promoted_repo['full_path']
        content_timeout = 30
        rpm_urls = get_repo_files_urls_by_url(promoted_url, timeout=content_timeout)
        assert rpm_urls, 'The promoted repository must serve RPMs before the failed sync'
        metadata_before_sync = target_sat.get_repomd(promoted_url.rstrip('/'))
        assert metadata_before_sync, 'The promoted repository must serve non-empty metadata'
        rpm_checksum = target_sat.checksum_by_url(rpm_urls[0], sum_type='sha256sum')
        missing_feed = repo_constants.FAKE_YUM_MISSING_REPO
        repo.url = missing_feed
        repo = repo.update(['url'])
        try:
            with pytest.raises(TaskFailedError) as failed_sync:
                repo.sync()
            task_id = failed_sync.value.task_id
            sync_result = api.ForemanTask(id=task_id).read_json()
            errors = sync_result['humanized']['errors']
            assert sync_result['result'] in ('error', 'warning'), sync_result['result']
            assert any(
                re.search(r'\b404\b', error) and missing_feed.rstrip('/') in error
                for error in errors
            ), f'Sync task {task_id} did not report the expected upstream 404: {errors}'
            assert library_package_ids() == packages_before_sync, 'Failed sync changed Library RPMs'
            assert get_repo_files_urls_by_url(promoted_url, timeout=content_timeout) == rpm_urls, (
                'Failed sync changed the promoted RPM set'
            )
            assert target_sat.get_repomd(promoted_url.rstrip('/')) == metadata_before_sync
            assert target_sat.checksum_by_url(rpm_urls[0], sum_type='sha256sum') == rpm_checksum
        finally:
            repo.url = source_url
            repo = repo.update(['url'])

        repo.sync(data={'skip_metadata_check': True})
        assert library_package_ids() == packages_before_sync, 'Retry changed the original RPM set'

    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        [{'content_type': 'yum', 'url': settings.repos.yum_2.url}],
        ids=['yum_fake_2'],
        indirect=True,
    )
    def test_positive_resynchronize_rpm_repo(self, repo, target_sat):
        """Check that repository content is resynced after packages were
        removed from repository

        :id: a5c056ab-16c3-4052-b53d-818163b9983e

        :parametrized: yes

        :expectedresults: Repository has updated non-zero packages count

        :BZ: 1459845, 1318004

        """
        # Synchronize it
        repo.sync()
        assert repo.read().content_counts['rpm'] >= 1
        # Find repo packages and remove them
        packages = target_sat.api.Package(repository=repo).search(query={'per_page': '1000'})
        repo.remove_content(data={'ids': [package.id for package in packages]})
        assert repo.read().content_counts['rpm'] == 0
        # Re-synchronize repository
        repo.sync()
        assert repo.read().content_counts['rpm'] >= 1

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {id: {'name': name} for id, name in datafactory.valid_data_list().items()}
        ),
        indirect=True,
    )
    def test_positive_delete(self, repo):
        """Create a repository with different names and then delete it.

        :id: 29c2571a-b7fb-4ec7-b433-a1840758bcb0

        :parametrized: yes

        :expectedresults: The repository deleted successfully.

        :CaseImportance: Critical
        """
        repo.delete()
        with pytest.raises(HTTPError):
            repo.read()

    @pytest.mark.upgrade
    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        [{'content_type': 'yum', 'url': settings.repos.yum_2.url}],
        ids=['yum_fake_2'],
        indirect=True,
    )
    def test_positive_delete_rpm(self, repo):
        """Check if rpm repository with packages can be deleted.

        :id: d61c8c8b-2b77-4bff-b215-fa2b7c05aa78

        :parametrized: yes

        :expectedresults: The repository deleted successfully.

        """
        repo.sync()
        # Check that there is at least one package
        assert repo.read().content_counts['rpm'] >= 1
        repo.delete()
        with pytest.raises(HTTPError):
            repo.read()

    @pytest.mark.upgrade
    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {'yum': {'content_type': 'yum', 'unprotected': False, 'url': settings.repos.yum_2.url}}
        ),
        indirect=True,
    )
    def test_positive_access_protected_repository(self, module_org, repo, target_sat):
        """Access protected/https repository data file URL using organization
        debug certificate

        :id: 4dba5b31-1818-45dd-a9bd-3ec627c3db57

        :parametrized: yes

        :customerscenario: true

        :expectedresults: The repository data file successfully accessed.

        :BZ: 1242310

        :CaseImportance: High
        """
        repo.sync()
        repo_data_file_url = urljoin(repo.full_path, 'repodata/repomd.xml')
        # ensure the url is based on the protected base server URL
        assert repo_data_file_url.startswith(target_sat.url)
        # try to access repository data without organization debug certificate
        response = client.get(repo_data_file_url, verify=False)
        assert response.status_code == 403
        # get the organization debug certificate
        cert_content = module_org.download_debug_certificate()
        # save the organization debug certificate to file
        cert_file_path = f'{tempfile.gettempdir()}/{module_org.label}.pem'
        with open(cert_file_path, 'w') as cert_file:
            cert_file.write(cert_content)
        # access repository data with organization debug certificate
        response = client.get(repo_data_file_url, cert=cert_file_path, verify=False)
        assert response.status_code == 200

    @pytest.mark.upgrade
    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {'yum': {'content_type': 'yum', 'unprotected': True, 'url': settings.repos.yum_2.url}}
        ),
        indirect=True,
    )
    def test_positive_access_unprotected_repository(self, module_org, repo, target_sat):
        """Access files in unprotected repository over HTTP and HTTPS

        :id: 43fe24c8-7a50-4d38-8259-b23e5ed5800a

        :parametrized: yes

        :expectedresults: The repository data file is successfully accessed.

        :CaseImportance: Medium
        """
        repo.sync()
        repo_data_file_url = urljoin(repo.full_path, 'repodata/repomd.xml')
        # ensure the repo url is based on the base server URL
        assert repo_data_file_url.startswith(target_sat.url)
        # try to access repository data without organization debug certificate
        response = client.get(repo_data_file_url, verify=False)
        assert response.status_code == 200
        # now download with http protocol
        parsed = urlparse(repo_data_file_url)
        parsed_replaced = parsed._replace(scheme='http')
        new_repo_data_file_url = urlunparse(parsed_replaced)
        response = client.get(new_repo_data_file_url, verify=False)
        assert response.status_code == 200

    @pytest.mark.upgrade
    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        [{'content_type': 'yum', 'unprotected': False, 'url': settings.repos.module_stream_1.url}],
        ids=['protected_yum'],
        indirect=True,
    )
    def test_module_stream_repository_crud_operations(self, repo):
        """Verify that module stream api calls works with product having other type
        repositories.

        :id: 61a5d24e-d4da-487d-b6ea-9673c05ceb60

        :parametrized: yes

        :expectedresults: module stream repo create, update, delete api calls should work with
         count of module streams

        :CaseImportance: Critical
        """
        repo.sync()
        assert repo.read().content_counts['module_stream'] == 7

        repo.url = settings.repos.module_stream_0.url
        repo = repo.update(['url'])
        repo.sync()
        assert repo.read().content_counts['module_stream'] >= 14

        repo.delete()
        with pytest.raises(HTTPError):
            repo.read()

    def test_positive_recreate_pulp_repositories(self, module_sca_manifest_org, target_sat):
        """Verify that deleted Pulp Repositories can be recreated using the
        command 'foreman-rake katello:correct_repositories COMMIT=true'

        :id: 2167d548-5af1-43e7-9f05-cc340d722aa8

        :customerscenario: True

        :BZ: 1908101

        :expectedresults: foreman-rake katello:correct_repositories COMMIT=true recreates deleted
         repos with no TaskErrors
        """
        repo_id = target_sat.api_factory.enable_rhrepo_and_fetchid(
            basearch='x86_64',
            org_id=module_sca_manifest_org.id,
            product=constants.PRDS['rhel'],
            repo=constants.REPOS['rhst7']['name'],
            reposet=constants.REPOSET['rhst7'],
            releasever=None,
        )
        repo = target_sat.api.Repository(id=repo_id)
        repo.sync(timeout=1500)
        version_href = repo.read_json()['version_href']
        repository_href = target_sat.pulp_api(version_href)['repository']
        # Deliberately corrupt the backend state so correct_repositories has work to do.
        deletion_task_href = target_sat.pulp_api(repository_href, method='DELETE')['task']
        deletion_task, _ = wait_for(
            lambda: target_sat.pulp_api(deletion_task_href),
            fail_condition=lambda task: (
                task['state'] not in ('completed', 'failed', 'canceled', 'skipped')
            ),
            timeout=300,
            delay=2,
        )
        assert deletion_task['state'] == 'completed', (
            f'Pulp task {deletion_task_href} ended in {deletion_task["state"]}: '
            f'{deletion_task.get("error")}'
        )
        command_output = target_sat.execute(
            'podman exec foreman foreman-rake katello:correct_repositories COMMIT=true'
        )
        assert command_output.status == 0, command_output.stderr
        assert 'Recreating' in command_output.stdout
        assert 'TaskError' not in command_output.stdout

    def test_positive_mirroring_policy(self, target_sat):
        """Assert that the content of a repository with 'Mirror Policy' enabled
        is restored properly after resync.

        :id: cbf1c781-cb96-4b4a-bae2-15c9f5be5e50

        :steps:
            1. Create and sync a repo with 'Mirror Policy - mirror complete' enabled.
            2. Remove all packages from the repo and upload another one.
            3. Resync the repo again.
            4. Check the content was restored properly.

        :expectedresults:
            1. The resync restores the original content properly.

        """
        repo_url = settings.repos.yum_0.url
        packages_count = constants.FAKE_0_YUM_REPO_PACKAGES_COUNT

        org = target_sat.api.Organization().create()
        prod = target_sat.api.Product(organization=org).create()
        repo = target_sat.api.Repository(
            download_policy='immediate',
            mirroring_policy='mirror_complete',
            product=prod,
            url=repo_url,
        ).create()
        repo.sync()
        repo = repo.read()
        assert repo.content_counts['rpm'] == packages_count

        # remove all packages from the repo and upload another one
        packages = target_sat.api.Package(repository=repo).search(query={'per_page': '1000'})
        repo.remove_content(data={'ids': [package.id for package in packages]})

        with open(DataFile.RPM_TO_UPLOAD, 'rb') as handle:
            repo.upload_content(files={'content': handle})

        repo = repo.read()
        assert repo.content_counts['rpm'] == 1
        files = get_repo_files_by_url(repo.full_path)
        assert len(files) == 1
        assert constants.RPM_TO_UPLOAD in files

        # resync the repo again and check the content
        repo.sync()

        repo = repo.read()
        assert repo.content_counts['rpm'] == packages_count
        files = get_repo_files_by_url(repo.full_path)
        assert len(files) == packages_count
        assert constants.RPM_TO_UPLOAD not in files

    @pytest.mark.parametrize('policy', ['additive', 'mirror_content_only'])
    def test_positive_sync_with_treeinfo_ignore(
        self, target_sat, function_sca_manifest_org, policy
    ):
        """Verify that the treeinfo file is not synced when added to ignorable content
        and synced otherwise. Check for applicable mirroring policies.

        :id: d7becf1d-3883-468d-88c4-d513a2e2e90a

        :parametrized: yes

        :steps:
            1. Enable RHEL8 BaseOS KS repo.
            2. Add `treeinfo` to ignorable content and sync, check it's missing.
            3. Remove the `treeinfo` from ignorable content, resync, check again.

        :expectedresults:
            1. The sync should succeed.
            2. The treeinfo file should be missing when in ignorable content and present otherwise.

        :customerscenario: true

        :BZ: 2174912, 2135215

        """
        distro = 'rhel8_bos'
        repo_id = target_sat.api_factory.enable_rhrepo_and_fetchid(
            basearch='x86_64',
            org_id=function_sca_manifest_org.id,
            product=constants.REPOS['kickstart'][distro]['product'],
            reposet=constants.REPOS['kickstart'][distro]['reposet'],
            repo=constants.REPOS['kickstart'][distro]['name'],
            releasever=constants.REPOS['kickstart'][distro]['version'],
        )
        repo = target_sat.api.Repository(id=repo_id).read()

        repo.mirroring_policy = policy
        repo.ignorable_content = ['treeinfo']
        repo = repo.update(['mirroring_policy', 'ignorable_content'])
        repo.sync()
        with pytest.raises(AssertionError):
            target_sat.checksum_by_url(f'{repo.full_path}.treeinfo')

        repo.ignorable_content = []
        repo = repo.update(['ignorable_content'])
        repo.sync()
        assert target_sat.checksum_by_url(f'{repo.full_path}.treeinfo'), (
            'The treeinfo file is missing in the KS repo but it should be there.'
        )


@pytest.mark.run_in_one_thread
class TestRepositorySync:
    """Tests for ``/katello/api/repositories/:id/sync``."""

    def test_positive_sync_repos_with_lots_files(self, target_sat):
        """Attempt to synchronize repository containing a lot of files inside
        rpms.

        :id: 2cc09ce3-d5df-4caa-956a-78f83a7735ca

        :customerscenario: true

        :BZ: 1404345

        :expectedresults: repository was successfully synchronized
        """
        org = target_sat.api.Organization().create()
        product = target_sat.api.Product(organization=org).create()
        repo = target_sat.api.Repository(product=product, url=settings.repos.yum_8.url).create()
        response = repo.sync()
        assert response, f"Repository {repo} failed to sync."

    @pytest.mark.build_sanity
    def test_positive_sync_rh(self, module_sca_manifest_org, target_sat):
        """Sync RedHat Repository.

        :id: d69c44cd-753c-4a75-9fd5-a8ed963b5e04

        :expectedresults: Synced repo should fetch the data successfully.

        """
        repo_id = target_sat.api_factory.enable_rhrepo_and_fetchid(
            basearch='x86_64',
            org_id=module_sca_manifest_org.id,
            product=constants.PRDS['rhel'],
            repo=constants.REPOS['rhst7']['name'],
            reposet=constants.REPOSET['rhst7'],
            releasever=None,
        )
        target_sat.api.Repository(id=repo_id).sync()

    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        [{'content_type': 'yum', 'url': repo_constants.FAKE_0_YUM_REPO_STRING_BASED_VERSIONS}],
        ids=['yum_repo'],
        indirect=True,
    )
    def test_positive_sync_yum_with_string_based_version(self, repo):
        """Sync Yum Repo with string based versions on update-info.

        :id: 22eaef61-0fd9-4db0-abd7-433e23c2686d

        :parametrized: yes

        :expectedresults: Synced repo should fetch the data successfully and
         parse versions as string.

        :customerscenario: true

        :BZ: 1741011
        """
        repo.sync()
        repo = repo.read()

        for key, count in constants.FAKE_0_YUM_REPO_STRING_BASED_VERSIONS_COUNTS.items():
            assert repo.content_counts[key] == count

    @pytest.mark.stubbed
    def test_positive_sync_rh_app_stream(self):
        """Sync RedHat Appstream Repository.

        :id: 44810877-15cd-48c4-aa85-5881b5c4410e

        :expectedresults: Synced repo should fetch the data successfully and
         it should contain the module streams.

        """
        pass

    def test_positive_bulk_cancel_sync(self, target_sat, module_sca_manifest_org):
        """Bulk cancel 10+ repository syncs

        :id: f9bb1c95-d60f-4c93-b32e-09d58ebce80e

        :steps:
            1. Add 10+ repos and sync all of them
            2. Cancel all of the syncs
            3. Check Foreman Tasks and /var/log/messages

        :expectedresults: All the syncs stop successfully.

        :CaseImportance: High

        :CaseAutomation: Automated
        """
        repo_ids = []
        for repo in constants.BULK_REPO_LIST:
            repo_id = target_sat.api_factory.enable_rhrepo_and_fetchid(
                basearch='x86_64',
                org_id=module_sca_manifest_org.id,
                product=repo['product'],
                repo=repo['name'],
                reposet=repo['reposet'],
                releasever=repo['releasever'],
            )
            repo_ids.append(repo_id)
            rh_repo = target_sat.api.Repository(id=repo_id).read()
            rh_repo.download_policy = 'immediate'
            rh_repo = rh_repo.update()
        sync_ids = []
        for repo_id in repo_ids:
            sync_task = target_sat.api.Repository(id=repo_id).sync(synchronous=False)
            sync_ids.append(sync_task['id'])
        target_sat.api.ForemanTask().bulk_cancel(data={"task_ids": sync_ids[0:5]})
        # Give some time for sync cancels to calm down
        time.sleep(30)
        target_sat.api.ForemanTask().bulk_cancel(data={"task_ids": sync_ids[5:]})
        for sync_id in sync_ids:
            sync_result = target_sat.api.ForemanTask(id=sync_id).poll(must_succeed=False)
            assert (
                'Task canceled' in sync_result['humanized']['errors']
                or 'No content added' in sync_result['humanized']['output']
            )
            # Find correlating pulp task using Foreman Task id
            prod_log_out = target_sat.execute(
                f'grep {sync_id} /var/log/foreman/production.log'
            ).stdout.splitlines()[0]
            correlation_id = re.search(r'\[I\|bac\|\w{8}\]', prod_log_out).group()[7:15]
            # Assert the cancellation was executed in Pulp
            result = target_sat.execute(
                f'grep "{correlation_id}" /var/log/messages | grep "Canceling task"'
            )
            assert result.status == 0

    @pytest.mark.parametrize(
        'repo_options',
        **parametrized([{'content_type': 'yum', 'url': repo_constants.CUSTOM_RPM_SHA}]),
        indirect=True,
    )
    def test_positive_sync_sha_repo(self, repo, target_sat):
        """Sync repository with 'sha' checksum, which uses 'sha1' in particular actually

        :id: b842a21d-639a-48aa-baf3-9244d8bc1415

        :parametrized: yes

        :customerscenario: true

        :BZ: 2024889

        :SubComponent: Pulp
        """
        sync_result = repo.sync()
        assert sync_result['result'] == 'success'
        result = target_sat.execute(
            'grep "Artifact() got an unexpected keyword argument" /var/log/messages'
        )
        assert result.status == 1

    def test_positive_sync_repo_null_contents_changed(self, module_sca_manifest_org, target_sat):
        """test for null contents_changed parameter on actions::katello::repository::sync.

        :id: f3923940-e097-4da3-aba7-b14dbcda857b

        :expectedresults: After syncing a repo and running that null contents_changed
            command, 0 rows should be returned(empty string)

        :CaseImportance: High

        :customerscenario: true

        :BZ: 2089580

        :CaseAutomation: Automated
        """
        repo_id = target_sat.api_factory.enable_rhrepo_and_fetchid(
            basearch='x86_64',
            org_id=module_sca_manifest_org.id,
            product=constants.PRDS['rhel'],
            repo=constants.REPOS['rhst7']['name'],
            reposet=constants.REPOSET['rhst7'],
            releasever=None,
        )
        target_sat.api.Repository(id=repo_id).sync()
        assert (
            target_sat.query_db(
                "select class,execution_plan_uuid,input "
                "from dynflow_actions where input LIKE '%\"contents_changed\":null%'"
                " AND class = 'Actions::Katello::Repository::Sync'"
            )
            == []
        )

    def test_positive_validate_async_operation_response(
        self, function_sca_manifest_org, target_sat
    ):
        """Verify that RefreshDistribution action properly tracks Pulp tasks via AsyncOperationResponse.

        :id: 84dc1de1-2b9c-4545-8ced-4a6f0857b745

        :steps:
            1. Enable and sync a Red Hat repository
            2. Query the sync task's RefreshDistribution action
            3. Verify pulp_tasks array is populated with task information

        :expectedresults: RefreshDistribution action output contains pulp_tasks with
            proper AsyncOperationResponse data (task href, state, timestamps)

        :customerscenario: true

        :Verifies: SAT-44644
        """
        # Enable and sync a Red Hat repository
        repo_id = target_sat.api_factory.enable_rhrepo_and_fetchid(
            basearch='x86_64',
            org_id=function_sca_manifest_org.id,
            product=constants.PRDS['rhel'],
            repo=constants.REPOS['rhst7']['name'],
            reposet=constants.REPOSET['rhst7'],
            releasever=None,
        )

        # Ensure the distribution exists before the first sync updates it.
        target_sat.wait_for_tasks(
            search_query=(
                'label = Actions::Katello::Repository::MetadataGenerate'
                f' and resource_id = {repo_id}'
                ' and resource_type = Katello::Repository'
            ),
            search_rate=10,
            max_tries=6,
        )
        sync_task = target_sat.api.Repository(id=repo_id).sync()
        task_id = sync_task['id']

        # Print RefreshDistribution action output using foreman-rake console
        rake_command = (
            f"task = ForemanTasks::Task.find('{task_id}'); "
            "refresh_dist_action = task.execution_plan.actions.find do |action| "
            "action.class.name == 'Actions::Pulp3::Repository::RefreshDistribution' end; "
            "p refresh_dist_action.output;"
        )
        output = target_sat.execute(f'echo "{rake_command}" | foreman-rake console')

        # Verify the output contains pulp_tasks with proper AsyncOperationResponse data
        assert output.status == 0, 'Failed to query RefreshDistribution action'
        assert '"pulp_tasks"=>[]' not in output.stdout, (
            'Bug: pulp_tasks is empty - AsyncOperationResponse not captured'
        )
        assert '"state"=>"completed"' in output.stdout or '"state"=>"running"' in output.stdout, (
            'Pulp task state not found in output'
        )
        assert '"pulp_href"=>' in output.stdout, 'Pulp task href not found in output'
        assert '"name"=>"pulpcore.app.tasks.base.ageneral_update"' in output.stdout, (
            'Expected pulpcore task name not found'
        )

    @pytest.mark.parametrize(
        'distro',
        [
            ver
            for ver in settings.supportability.content_hosts.rhel.versions
            if isinstance(ver, int)
        ],
    )
    def test_positive_sync_kickstart_check_os(self, module_sca_manifest_org, distro, target_sat):
        """Sync rhel KS repo and assert that OS was created

        :id: f84bcf1b-717e-40e7-82ee-000eead45249

        :Parametrized: Yes

        :steps:
            1. Enable and sync a kickstart repo.
            2. Check that OS with corresponding version.

        :expectedresults:
            1. OS with corresponding version was created.

        """
        distro = f'rhel{distro}_bos' if distro > 7 else f'rhel{distro}'
        repo_id = target_sat.api_factory.enable_rhrepo_and_fetchid(
            basearch='x86_64',
            org_id=module_sca_manifest_org.id,
            product=constants.REPOS['kickstart'][distro]['product'],
            reposet=constants.REPOSET['kickstart'][distro],
            repo=constants.REPOS['kickstart'][distro]['name'],
            releasever=constants.REPOS['kickstart'][distro]['version'],
        )
        rh_repo = target_sat.api.Repository(id=repo_id).read()
        rh_repo.sync()

        major, *rest = constants.REPOS['kickstart'][distro]['version'].split('.')
        minor = rest[0] if rest else '0'
        os = target_sat.api.OperatingSystem().search(
            query={'search': f'name="RedHat" AND major="{major}" AND minor="{minor}"'}
        )
        assert len(os)

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {'yum': {'content_type': 'yum', 'unprotected': True, 'url': 'http://example.com'}}
        ),
        indirect=True,
    )
    def test_missing_content_id(self, repo, function_sca_manifest_org, target_sat):
        """Handle several cases of missing content ID correctly

        :id: f507790a-933b-4b3f-ac93-cade6967fbd2

        :parametrized: yes

        :setup:
            1. Create product and repo, sync repo

        :steps:
            1. Try to update repo URL
            2. Attempt to delete repo
            3. Refresh manifest file

        :expectedresults: Repo URL can be updated, repo can be deleted and manifest refresh works after repo delete

        :BZ:2032040
        """
        # Wait for async metadata generate task to finish
        time.sleep(5)
        # Get rid of the URL
        repo.url = ''
        repo = repo.update(['url'])
        assert repo.url is None
        # Now change the URL back
        repo.url = 'http://example.com'
        repo = repo.update(['url'])
        assert repo.url == 'http://example.com'
        # Now delete the Repo
        repo.delete()
        with pytest.raises(HTTPError):
            repo.read()
        output = target_sat.cli.Subscription.refresh_manifest(
            {'organization-id': function_sca_manifest_org.id}
        )
        assert 'Candlepin job status: SUCCESS' in output, 'Failed to refresh manifest'

    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    def test_positive_sync_rpm_missing_filelists(self, target_sat):
        """Synchronize a yum-type repository with missing filelists

        :id: 6a5a3d4d-f9b1-4a2c-8e5d-2b9c4d8f7e6a

        :expectedresults: Repository sync should complete successfully even when
            RPM packages are missing filelists metadata and SSL verification is disabled.

        :CaseImportance: Medium

        :verifies: SAT-30999
        """
        org = target_sat.api.Organization().create()
        product = target_sat.api.Product(organization=org).create()
        repo = target_sat.api.Repository(
            product=product,
            content_type='yum',
            url=settings.repos.rpm_missing_filelists.url,
        ).create()

        # Sync the repository
        response = repo.sync()
        assert response['result'] == 'success', f"Repository {repo} failed to sync."

        # Verify repository was synchronized successfully
        repo = repo.read()
        assert repo.last_sync is not None, "Repository was not synced successfully."


class TestDockerRepository:
    """Tests specific to using ``Docker`` repositories."""

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            [
                {
                    'content_type': 'docker',
                    'docker_upstream_name': settings.container.upstream_name,
                    'name': name,
                    'url': settings.container.registry_hub,
                }
                for name in datafactory.valid_docker_repository_names()
            ]
        ),
        indirect=True,
    )
    def test_positive_create(self, repo_options, repo):
        """Create a Docker-type repository

        :id: 2ce5b52d-8470-4c33-aeeb-9aee1af1cd74

        :parametrized: yes

        :expectedresults: A repository is created with a Docker repository.

        :CaseImportance: Critical
        """
        for k in 'name', 'docker_upstream_name', 'content_type':
            assert getattr(repo, k) == repo_options[k]

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                'large_repo': {
                    'content_type': 'docker',
                    'docker_upstream_name': settings.container_repo.registries.redhat.repos_to_sync[
                        0
                    ],
                    'name': gen_string('alphanumeric', 10),
                    'url': settings.container_repo.registries.redhat.url,
                    'upstream_username': settings.container_repo.registries.redhat.username,
                    'upstream_password': settings.container_repo.registries.redhat.password,
                }
            }
        ),
        indirect=True,
    )
    def test_positive_cancel_docker_repo_sync(self, repo, target_sat):
        """Cancel a large, syncing Docker-type repository

        :id: 86534979-be49-40ad-8290-05ac71c801b2

        :steps:
            1. Create new product
            2. Create docker repo with:
                a. URL - https://registry.redhat.io
                b. Repo - from container_repo.registries.redhat.repos_to_sync
            3. Sync repo
            4. Cancel sync
            5. Assert sync has stopped

        :expectedresults: The docker-type repo is not synced, and the sync cancels successfully.

        :CaseImportance: High

        :CaseAutomation: Automated
        """
        sync_task = repo.sync(synchronous=False)
        # Need to wait for sync to actually start up
        wait_for(
            lambda: target_sat.api.ForemanTask(id=sync_task['id']).read().state == 'running',
            timeout=5,
        )
        target_sat.api.ForemanTask().bulk_cancel(data={"task_ids": [sync_task['id']]})
        sync_task = target_sat.api.ForemanTask(id=sync_task['id']).poll(must_succeed=False)
        assert 'Task canceled' in sync_task['humanized']['errors']
        assert 'No content added' in sync_task['humanized']['output']

    @pytest.mark.parametrize(
        'repo_options_custom_product',
        **datafactory.parametrized(
            {
                settings.container.upstream_name: {
                    'content_type': 'docker',
                    'docker_upstream_name': settings.container.upstream_name,
                    'name': gen_string('alphanumeric', 10),
                    'url': settings.container.registry_hub,
                }
            }
        ),
        indirect=True,
    )
    def test_positive_delete_product_with_synced_repo(
        self, repo_options_custom_product, target_sat
    ):
        """Create and sync a Docker-type repository, delete the product.

        :id: c3d33836-54df-484d-97e1-f9fc9e22d23c

        :parametrized: yes

        :expectedresults: A product with a synced Docker repository can be deleted.

        :CaseImportance: High

        :customerscenario: true

        :BZ: 1867287
        """
        repo = target_sat.api.Repository(**repo_options_custom_product).create()
        repo.sync(timeout=600)
        assert repo.read().content_counts['docker_manifest'] >= 1
        assert repo.product.delete()

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized({'docker': {'content_type': 'docker'}}),
        indirect=True,
    )
    def test_positive_update_name(self, repo):
        """Update a repository's name.

        :id: 6dff0c90-170f-40b9-9347-8ec97d89f2fd

        :parametrized: yes

        :expectedresults: The repository's name is updated.

        :CaseImportance: Critical

        :BZ: 1194476
        """
        # The only data provided with the PUT request is a name. No other
        # information about the repository (such as its URL) is provided.
        new_name = gen_string('alpha')
        repo.name = new_name
        repo = repo.update(['name'])
        assert repo.name == new_name

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                'private_registry': {
                    'content_type': 'docker',
                    'docker_upstream_name': settings.docker.private_registry_name,
                    'name': gen_string('alpha'),
                    'upstream_username': settings.docker.private_registry_username,
                    'upstream_password': settings.docker.private_registry_password,
                    'url': settings.docker.private_registry_url,
                }
            }
        ),
        indirect=True,
    )
    def test_positive_synchronize_private_registry(self, repo):
        """Create and sync a Docker-type repository from a private registry

        :id: c71fe7c1-1160-4145-ac71-f827c14b1027

        :parametrized: yes

        :expectedresults: A repository is created with a private Docker
            repository and it is synchronized.

        :customerscenario: true

        :BZ: 1475121

        """
        repo.sync()
        assert repo.read().content_counts['docker_manifest'] >= 1

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                'docker_redhat': {
                    'content_type': 'docker',
                    'docker_upstream_name': settings.docker.private_registry_name,
                    'name': gen_string('alpha'),
                    'upstream_username': gen_string('alpha'),
                    'upstream_password': gen_string('alpha'),
                    'url': 'https://redhat.com',
                }
            }
        ),
        indirect=True,
    )
    def test_negative_synchronize_private_registry_wrong_repo(self, repo_options, repo):
        """Create and try to sync a Docker-type repository from a private
        registry providing wrong repository the sync must fail with
        reasonable error message.

        :id: 16c21aaf-796e-4e29-b3a1-7d93de0d6257

        :parametrized: yes

        :expectedresults: A repository is created with a private Docker \
            repository and sync fails with reasonable error message.

        :customerscenario: true

        :BZ: 1475121, 1580510

        """
        msg = "Pulp task error"
        with pytest.raises(TaskFailedError, match=msg):
            repo.sync()

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                'private_registry': {
                    'content_type': 'docker',
                    'docker_upstream_name': settings.docker.private_registry_name,
                    'name': gen_string('alpha'),
                    'upstream_username': settings.docker.private_registry_username,
                    'url': settings.docker.private_registry_url,
                }
            }
        ),
        indirect=True,
    )
    def test_positive_create_docker_repo_with_private_registry_no_passwd(
        self, repo_options, module_product, target_sat
    ):
        """Create a Docker-type repository from a private registry
        with username but without password.

        :id: 9e4e2139-a990-4e76-a1db-a7be3fd3654b

        :parametrized: yes

        :expectedresults: A Docker repository is created successfully
            with a private registry using username but no password.

        :customerscenario: true

        """
        repo = target_sat.api.Repository(**repo_options).create()
        assert repo.id
        assert repo.content_type == 'docker'
        assert repo.docker_upstream_name == settings.docker.private_registry_name
        assert repo.upstream_username == settings.docker.private_registry_username
        assert repo.url == settings.docker.private_registry_url

    @pytest.mark.upgrade
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                settings.container.upstream_name: {
                    'content_type': 'docker',
                    'include_tags': ['latest'],
                    'docker_upstream_name': settings.container.upstream_name,
                    'name': gen_string('alphanumeric', 10),
                    'url': settings.container.registry_hub,
                }
            }
        ),
        indirect=True,
    )
    def test_positive_synchronize_docker_repo_with_included_tags(self, repo_options, repo):
        """Check if only included tags are synchronized

        :id: 3d0f9aad-d564-4d2e-acc5-d71c35f52703

        :parametrized: yes

        :expectedresults: Only included tag is synchronized
        """
        repo.sync()
        repo = repo.read()
        assert repo.include_tags == repo_options['include_tags']
        assert repo.content_counts['docker_tag'] == 1

    @pytest.mark.upgrade
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            [
                {
                    'content_type': 'docker',
                    'docker_upstream_name': item['upstream_name'],
                    'name': gen_string('alpha'),
                    'url': settings.container.pulp.registry_hub,
                }
                for item in LABELLED_REPOS
            ]
        ),
        indirect=True,
    )
    def test_positive_synchronize_docker_repo_with_manifest_labels(
        self, target_sat, repo_options, repo
    ):
        """Verify the container manifests and manifest_lists labels were indexed properly during
            the repo sync.

        :id: c865d350-fd19-43fb-b9fd-5ef86cbe3e09

        :parametrized: yes

        :steps:
            1. Sync container-type repositories with some labels, annotations
               and bootable and flatpak flags.
            2. Verify all manifests and manifest_lists in each repo contain the expected keys.
            3. Verify the manifests and manifest_lists count matches the repository content counts
               and the expectation.
            4. Verify the values meet the expectations specific for each repo.

        :expectedresults: Container labels were indexed properly.
        """
        repo.sync()
        repo = repo.read()

        for entity_type in ['manifest', 'manifest_list']:
            entity_data = (
                target_sat.api.Repository(id=repo.id).docker_manifests()['results']
                if entity_type == 'manifest'
                else target_sat.api.Repository(id=repo.id).docker_manifest_lists()['results']
            )

            assert all([CONTAINER_MANIFEST_LABELS.issubset(m.keys()) for m in entity_data]), (
                f'Some expected key is missing in the repository {entity_type}s'
            )
            expected_values = next(
                (i for i in LABELLED_REPOS if i['upstream_name'] == repo.docker_upstream_name), None
            )
            assert expected_values, f'{repo.docker_upstream_name} not found in {LABELLED_REPOS}'
            expected_values = expected_values[entity_type]
            assert len(entity_data) == repo.content_counts[f'docker_{entity_type}'], (
                f'{entity_type}s count does not match the repository content counts'
            )
            assert len(entity_data) == expected_values['count'], (
                f'{entity_type}s count does not meet the expectation'
            )
            assert all([m['is_bootable'] == expected_values['bootable'] for m in entity_data]), (
                'Unexpected is_bootable flag'
            )
            assert all([m['is_flatpak'] == expected_values['flatpak'] for m in entity_data]), (
                'Unexpected is_flatpak flag'
            )
            assert all(
                [len(m['labels']) == expected_values['labels_count'] for m in entity_data]
            ), 'Unexpected labels count'
            assert all(
                [len(m['annotations']) == expected_values['annotations_count'] for m in entity_data]
            ), 'Unexpected annotations count'

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                settings.container.upstream_name: {
                    'content_type': 'docker',
                    'docker_upstream_name': settings.container.upstream_name,
                    'name': gen_string('alphanumeric', 10),
                    'url': settings.container.registry_hub,
                }
            }
        ),
        indirect=True,
    )
    def test_positive_manifests_lists_in_docker_tags(self, target_sat, repo_options, repo):
        """Ensure list-type manifests of all docker tags contain nested manifests.

        :id: 1d7ae5d9-ae93-4dd8-89d0-145a8e5481f6

        :parametrized: yes

        :setup: A container repo holding some manifest lists.

        :expectedresults: All list-type manifests contain nested manifests.
        """
        repo.sync()
        all_tags = target_sat.api.DockerTag().search(query={'per_page': '999'})
        manifest_lists = [t for t in all_tags if t.manifest['manifest_type'] == 'list']
        assert manifest_lists, 'No manifests of "list" type found'
        assert all('manifests' in lst.manifest for lst in manifest_lists)
        assert all(len(lst.manifest['manifests']) > 0 for lst in manifest_lists)

    @pytest.mark.skip(
        reason="Tests behavior that is no longer present in the same way, needs refactor"
    )
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                settings.container.upstream_name: {
                    'content_type': 'docker',
                    'docker_upstream_name': settings.container.upstream_name,
                    'name': gen_string('alphanumeric', 10),
                    'url': settings.container.registry_hub,
                }
            }
        ),
        indirect=True,
    )
    def test_positive_synchronize_docker_repo_set_tags_later(self, repo):
        """Verify that adding tags whitelist and re-syncing after
        synchronizing full repository doesn't remove content that was
        already pulled in

        :id: 6838e152-5fd9-4f25-ae04-67760571f6ba

        :parametrized: yes

        :expectedresults: Non-whitelisted tags are not removed
        """
        # TODO: add timeout support to sync(). This repo needs more than the default 300 seconds.
        repo.sync()
        repo = repo.read()
        assert len(repo.docker_tags_whitelist) == 0
        assert repo.content_counts['docker_tag'] >= 2

        tags = ['latest']
        repo.docker_tags_whitelist = tags
        repo.update(['docker_tags_whitelist'])
        repo.sync()
        repo = repo.read()

        assert repo.docker_tags_whitelist == tags
        assert repo.content_counts['docker_tag'] >= 2

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                settings.container.upstream_name: {
                    'content_type': 'docker',
                    'include_tags': ['latest', gen_string('alpha')],
                    'docker_upstream_name': settings.container.upstream_name,
                    'name': gen_string('alphanumeric', 10),
                    'url': settings.container.registry_hub,
                }
            }
        ),
        indirect=True,
    )
    def test_negative_synchronize_docker_repo_with_mix_valid_invalid_tags(self, repo_options, repo):
        """Set included tags to contain both valid and invalid (non-existing)
        tags. Check if only valid tags are synchronized

        :id: 7b66171f-5bf1-443b-9ca3-9614d66a0c6b

        :parametrized: yes

        :expectedresults: Only valid tag is synchronized
        """
        repo.sync()
        repo = repo.read()
        assert repo.include_tags == repo_options['include_tags']
        assert repo.content_counts['docker_tag'] == 1

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                settings.container.upstream_name: {
                    'content_type': 'docker',
                    'include_tags': [gen_string('alpha') for _ in range(3)],
                    'docker_upstream_name': settings.container.upstream_name,
                    'name': gen_string('alphanumeric', 10),
                    'url': settings.container.registry_hub,
                }
            }
        ),
        indirect=True,
    )
    def test_negative_synchronize_docker_repo_with_invalid_tags(self, repo_options, repo):
        """Set included tags to contain only invalid (non-existing)
        tags. Check that no data is synchronized.

        :id: c419da6a-1530-4f66-8f8e-d4ec69633356

        :parametrized: yes

        :expectedresults: Tags are not synchronized
        """
        repo.sync()
        repo = repo.read()
        assert repo.include_tags == repo_options['include_tags']
        assert repo.content_counts['docker_tag'] == 0


# TODO: un-comment when OSTREE functionality is restored in Satellite 6.11
# class TestOstreeRepository:
#     """Tests specific to using ``OSTree`` repositories."""
#
#     @pytest.mark.skipif(
#         (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
#     )
#     @pytest.mark.parametrize(
#         'repo_options',
#         **datafactory.parametrized(
#             [{'content_type': 'ostree', 'unprotected': False, 'url': FEDORA_OSTREE_REPO}]
#         ),
#         indirect=True,
#     )
#     def test_positive_create_ostree(self, repo_options, repo):
#         """Create ostree repository.
#
#         :id: f3332dd3-1e6d-44e2-8f24-fae6fba2de8d
#
#         :parametrized: yes
#
#         :expectedresults: A repository is created and has ostree type.
#
#         :CaseImportance: Critical
#         """
#         assert repo.content_type == repo_options['content_type']
#
#     @pytest.mark.skipif(
#         (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
#     )
#     @pytest.mark.parametrize(
#         'repo_options',
#         **datafactory.parametrized(
#             [{'content_type': 'ostree', 'unprotected': False, 'url': FEDORA_OSTREE_REPO}]
#         ),
#         indirect=True,
#     )
#     def test_positive_update_name(self, repo):
#         """Update ostree repository name.
#
#         :id: 4d9f1418-cc08-4c3c-a5dd-1d20fb9052a2
#
#         :parametrized: yes
#
#         :expectedresults: The repository name is updated.
#
#         :CaseImportance: Critical
#         """
#         new_name = gen_string('alpha')
#         repo.name = new_name
#         repo = repo.update(['name'])
#         assert repo.name == new_name
#
#     @pytest.mark.skipif(
#         (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
#     )
#     @pytest.mark.parametrize(
#         'repo_options',
#         **datafactory.parametrized(
#             [{'content_type': 'ostree', 'unprotected': False, 'url': OSTREE_REPO}]
#         ),
#         indirect=True,
#     )
#     def test_positive_update_url(self, repo):
#         """Update ostree repository url.
#
#         :id: 6ba45475-a060-42a7-bc9e-ea2824a5476b
#
#         :parametrized: yes
#
#         :expectedresults: The repository url is updated.
#
#         :CaseImportance: Critical
#         """
#         new_url = FEDORA_OSTREE_REPO
#         repo.url = new_url
#         repo = repo.update(['url'])
#         assert repo.url == new_url
#
#     @pytest.mark.upgrade
#     @pytest.mark.skipif(
#         (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
#     )
#     @pytest.mark.parametrize(
#         'repo_options',
#         **datafactory.parametrized(
#             [{'content_type': 'ostree', 'unprotected': False, 'url': FEDORA_OSTREE_REPO}]
#         ),
#         indirect=True,
#     )
#     def test_positive_delete_ostree(self, repo):
#         """Delete an ostree repository.
#
#         :id: 05db79ed-28c7-47fc-85f5-194a805d71ca
#
#         :parametrized: yes
#
#         :expectedresults: The ostree repository deleted successfully.
#
#         :CaseImportance: Critical
#         """
#         repo.delete()
#         with pytest.raises(HTTPError):
#             repo.read()
#
#     @pytest.mark.run_in_one_thread
#     @pytest.mark.upgrade
#     def test_positive_sync_rh_atomic(self, module_org):
#         """Sync RH Atomic Ostree Repository.
#
#         :id: 38c8aeaa-5ad2-40cb-b1d2-f0ac604f9fdd
#
#         :expectedresults: Synced repo should fetch the data successfully.
#
#         :customerscenario: true
#
#         :BZ: 1625783
#         """
#         with clone() as manifest:
#             upload_manifest(module_org.id, manifest.content)
#         repo_id = enable_rhrepo_and_fetchid(
#             org_id=module_org.id,
#             product=constants.PRDS['rhah'],
#             repo=constants.REPOS['rhaht']['name'],
#             reposet=constants.REPOSET['rhaht'],
#             releasever=None,
#             basearch=None,
#         )
#         call_entity_method_with_timeout(target_sat.api.Repository(id=repo_id).sync, timeout=1500)


class TestSRPMRepository:
    """Tests specific to using repositories containing source RPMs."""

    @pytest.mark.upgrade
    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        [{'url': repo_constants.FAKE_YUM_SRPM_REPO}],
        ids=['yum_fake'],
        indirect=True,
    )
    def test_positive_create_delete_srpm_repo(self, repo, target_sat):
        """Create a repository, sync SRPM contents and remove repo

        :id: e091a725-042f-43ca-99cc-c017c450ced9

        :parametrized: yes

        :expectedresults: The repository's contents include SRPM and able to remove repo

        :CaseImportance: Critical
        """
        repo.sync()
        assert repo.read().content_counts['srpm'] == 3
        assert len(target_sat.api.Srpms().search(query={'repository_id': repo.id})) == 3
        repo.delete()
        with pytest.raises(HTTPError):
            repo.read()

    @pytest.mark.upgrade
    def test_positive_srpm_upload_publish_promote_cv(
        self, module_org, module_lce, repo, module_target_sat
    ):
        """Upload SRPM to repository, add repository to content view
        and publish, promote content view

        :id: f87391c6-c18a-4c4f-81db-decbba7f1856

        :expectedresults: srpms can be listed in organization, content view, Lifecycle env
        """
        module_target_sat.api.ContentUpload(repository=repo).upload(
            filepath=DataFile.SRPM_TO_UPLOAD,
            content_type='srpm',
        )

        cv = module_target_sat.api.ContentView(organization=module_org, repository=[repo]).create()
        cv.publish()
        cv = cv.read()

        assert cv.repository[0].read().content_counts['srpm'] == 1
        assert (
            len(module_target_sat.api.Srpms().search(query={'organization_id': module_org.id})) >= 1
        )

        assert (
            len(
                module_target_sat.api.Srpms().search(
                    query={'content_view_version_id': cv.version[0].id}
                )
            )
            == 1
        )

    @pytest.mark.upgrade
    @pytest.mark.skipif(
        (not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url'
    )
    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized({'fake_srpm': {'url': repo_constants.FAKE_YUM_SRPM_REPO}}),
        indirect=True,
    )
    def test_positive_repo_sync_publish_promote_cv(self, module_org, module_lce, repo, target_sat):
        """Synchronize repository with SRPMs, add repository to content view
        and publish, promote content view

        :id: f87381c6-c18a-4c4f-82db-decbaa7f1846

        :parametrized: yes

        :expectedresults: srpms can be listed in organization, content view, Lifecycle env
        """
        repo.sync()

        cv = target_sat.api.ContentView(organization=module_org, repository=[repo]).create()
        cv.publish()
        cv = cv.read()

        assert cv.repository[0].read().content_counts['srpm'] == 3
        assert len(target_sat.api.Srpms().search(query={'organization_id': module_org.id})) >= 3

        assert (
            len(target_sat.api.Srpms().search(query={'content_view_version_id': cv.version[0].id}))
            >= 3
        )

        cv.version[0].promote(data={'environment_ids': module_lce.id, 'force': False})
        assert len(target_sat.api.Srpms().search(query={'environment_id': module_lce.id})) >= 3


class TestSRPMRepositoryIgnoreContent:
    """Test whether SRPM content can be ignored during sync.

    In particular sync of duplicate SRPMs would fail when using the flag
    ``ignorable_content``.

    :CaseComponent: Pulp

    :customerscenario: true

    :team: Phoenix

    :BZ: 1673215
    """

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                'ignore_enabled': {
                    'ignorable_content': ['srpm'],
                    'url': repo_constants.FAKE_YUM_SRPM_REPO,
                }
            }
        ),
        indirect=True,
    )
    def test_positive_ignore_srpm_duplicate(self, repo):
        """Test whether SRPM duplicated content can be ignored.

        :id: de03aaa1-1f95-4c28-9f53-362ceb113167

        :parametrized: yes

        :expectedresults: SRPM content is ignored during sync.
        """
        repo.sync()
        repo = repo.read()
        assert repo.content_counts['srpm'] == 0

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {'fake_duplicate': {'url': repo_constants.FAKE_YUM_SRPM_DUPLICATE_REPO}}
        ),
        indirect=True,
    )
    def test_positive_sync_srpm_duplicate(self, repo):
        """Test sync of SRPM duplicated repository.

        :id: 83749adc-0561-44c9-8710-eec600704dde

        :parametrized: yes

        :expectedresults: SRPM content is not ignored during the sync. No
            exceptions to be raised.
        """
        repo.sync()
        repo = repo.read()
        assert repo.content_counts['srpm'] == 2

    @pytest.mark.parametrize(
        'repo_options',
        **datafactory.parametrized(
            {
                'ignore_enabled': {
                    'ignorable_content': ['srpm'],
                    'url': repo_constants.FAKE_YUM_SRPM_REPO,
                }
            }
        ),
        indirect=True,
    )
    def test_positive_ignore_srpm_sync(self, repo):
        """Test whether SRPM content can be ignored during sync.

        :id: a2aeb307-00b2-42fe-a682-4b09474f389f

        :parametrized: yes

        :expectedresults: SRPM content is ignore during the sync.
        """
        repo.sync()
        repo = repo.read()
        assert repo.content_counts['srpm'] == 0
        assert repo.content_counts['erratum'] == 2


class TestFileRepository:
    """Specific tests for File Repositories"""

    @pytest.mark.parametrize(
        'repo_options',
        **parametrized([{'content_type': 'file', 'url': repo_constants.CUSTOM_FILE_REPO}]),
        indirect=True,
    )
    def test_positive_upload_file_to_file_repo(self, repo, target_sat):
        """Check arbitrary file can be uploaded to File Repository

        :id: fdb46481-f0f4-45aa-b075-2a8f6725e51b

        :steps:
            1. Create a File Repository
            2. Upload an arbitrary file to it

        :expectedresults: uploaded file is available under File Repository

        :CaseImportance: Critical

        :CaseAutomation: Automated
        """
        with open(DataFile.FAKE_FILE_NEW_NAME, 'rb') as handle:
            repo.upload_content(files={'content': handle})
        assert repo.read().content_counts['file'] == 1

        filesearch = target_sat.api.File().search(
            query={"search": f"name={constants.FAKE_FILE_NEW_NAME}"}
        )
        assert filesearch[0].name == constants.FAKE_FILE_NEW_NAME

    @pytest.mark.upgrade
    @pytest.mark.parametrize(
        'repo_options',
        **parametrized([{'content_type': 'file', 'url': repo_constants.CUSTOM_FILE_REPO}]),
        indirect=True,
    )
    def test_positive_remove_file(self, repo, target_sat):
        """Check arbitrary file can be removed from File Repository

        :id: 65068b4c-9018-4baa-b87b-b6e9d7384a5d

        :Setup:
            1. Create a File Repository
            2. Upload an arbitrary file to it

        :steps: Remove a file from File Repository

        :expectedresults: file is not listed under File Repository after
            removal

        :CaseImportance: Critical

        :CaseAutomation: Automated
        """
        repo.upload_content(files={'content': DataFile.RPM_TO_UPLOAD.read_bytes()})
        assert repo.read().content_counts['file'] == 1

        file_detail = target_sat.api.File().search(query={'repository_id': repo.id})

        repo.remove_content(data={'ids': [file_detail[0].id], 'content_type': 'file'})
        assert repo.read().content_counts['file'] == 0

    def test_positive_file_repo_accessible_via_pulp_isos(self, target_sat):
        """Verify file repositories are accessible via /pulp/isos path

        :id: fa57b02d-433b-4f2a-8d28-0b1b856ced01

        :steps:
            1. Create an organization
            2. Create a product
            3. Create a file-type repository with a valid file repo URL
            4. Sync the repository
            5. Access the repository via /pulp/isos/{org}/Library/custom/{product}/{repo}/
            6. Verify files are accessible with HTTP 200 response

        :expectedresults:
            1. Repository syncs successfully
            2. Files are accessible via /pulp/isos path
            3. HTTP response is 200 OK

        :Verifies: SAT-47194
        """
        org = target_sat.api.Organization().create()
        product = target_sat.api.Product(organization=org).create()
        repo = target_sat.api.Repository(
            product=product,
            content_type='file',
            url=repo_constants.CUSTOM_FILE_REPO,
        ).create()

        repo.sync()
        repo = repo.read()
        assert repo.content_counts['file'] > 0, 'Repository should contain files after sync'

        # Construct /pulp/isos path from repo.full_path
        # repo.full_path returns /pulp/content/... but we need to test /pulp/isos/...
        content_path = urlparse(repo.full_path).path
        iso_path = content_path.replace('/pulp/content/', '/pulp/isos/')

        # Use target_sat.hostname instead of localhost for IPv6 compatibility
        result = target_sat.execute(
            f'curl -k -s -o /dev/null -w "%{{http_code}}" https://{target_sat.hostname}{iso_path}'
        )

        assert result.status == 0, f'curl command failed: {result.stderr}'
        assert result.stdout.strip() == '200', (
            f'Expected HTTP 200 for {iso_path}, got {result.stdout.strip()}'
        )

    @pytest.mark.parametrize(
        'repo_options',
        **parametrized([{'content_type': 'file', 'url': repo_constants.CUSTOM_FILE_REPO}]),
        indirect=True,
    )
    def test_positive_sync_file_repo_with_skip_metadata_check(self, repo, target_sat):
        """Verify skip_metadata_check parameter is accepted for file repositories

        :id: 55feff08-7705-4f47-885a-1e1ba7b13c38

        :steps:
            1. Create a file repository
            2. Sync the repository normally
            3. Sync again with skip_metadata_check=True

        :expectedresults:
            1. Initial sync succeeds
            2. Sync with skip_metadata_check succeeds without error
            3. Previously would error with "Cannot skip metadata check on non-yum/deb repositories"

        :Verifies: SAT-49549
        """
        # Initial sync
        repo.sync()
        repo = repo.read()
        assert repo.content_counts['file'] > 0, 'Repository should contain files after sync'

        # Sync with skip_metadata_check - should not raise an error
        result = repo.sync(data={'skip_metadata_check': True})
        assert result, 'Sync with skip_metadata_check should succeed'

        # Verify repository still has content
        repo = repo.read()
        assert repo.content_counts['file'] > 0, 'Repository should still contain files'


@pytest.mark.skip_if_not_set('container_repo')
class TestTokenAuthContainerRepository:
    """These test are similar to the ones in ``TestDockerRepository``,
    but test with more container registries and registries that use
    really long (>255 or >1024) tokens for passwords.

    :CaseComponent: ContainerImageManagement

    :team: Artemis
    """

    def test_positive_create_with_long_token(
        self, module_org, module_product, request, module_target_sat
    ):
        """Create and sync Docker-type repo from the Red Hat Container registry
        Using token based auth, with very long tokens (>255 characters).

        :id: 79ce54cd-6353-457f-a6d1-08162a1bbe1d

        :parametrized: yes

        :expectedresults: repo from registry with long password can be created
         and synced
        """
        # Make sure there is a long token repo to sync with
        container_repos = [
            repo
            for _, repo in settings.container_repo.registries.items()
            if getattr(repo, 'long_pass', False)
        ]
        try:
            container_repo = container_repos[0]
        except IndexError:
            pytest.skip('No registries with "long_pass" set to true')

        to_clean = []

        @request.addfinalizer
        def clean_repos():
            for repo in to_clean:
                try:
                    repo.delete(synchronous=False)
                except Exception:
                    logger.exception(f'Exception cleaning up docker repo:\n{repo}')

        for docker_repo_name in container_repo.repos_to_sync:
            repo_options = dict(
                content_type='docker',
                docker_upstream_name=docker_repo_name,
                name=gen_string('alpha'),
                upstream_username=container_repo.username,
                upstream_password=container_repo.password,
                url=container_repo.url,
            )
            repo_options['organization'] = module_org
            repo_options['product'] = module_product

            # First we want to confirm the provided token is > 255 characters
            if not len(repo_options['upstream_password']) > 255:
                pytest.skip('The "long_pass" registry does not meet length requirement')

            repo = module_target_sat.api.Repository(**repo_options).create()
            to_clean.append(repo)

            repo = repo.read()
            for field in 'name', 'docker_upstream_name', 'content_type', 'upstream_username':
                assert getattr(repo, field) == repo_options[field]
            repo.sync(timeout=900)
            assert repo.read().content_counts['docker_manifest'] > 1

    try:
        container_repo_keys = settings.container_repo.registries.keys()
    except AttributeError:
        container_repo_keys = []

    @pytest.mark.parametrize('repo_key', container_repo_keys)
    def test_positive_tag_whitelist(
        self, request, repo_key, module_org, module_product, module_target_sat
    ):
        """Create and sync Docker-type repos from multiple supported registries with a tag whitelist

        :id: 4f8ea85b-4c69-4da6-a8ef-bd467ee35147

        :parametrized: yes

        :expectedresults:
            1. Repos are created with correct fields.
            2. After sync, at least one docker manifest is present.
            3. The whitelisted 'latest' tag is synced.
            4. No unexpected tags are synced beyond 'latest' and its cosign sig companions
               (sha256-<hash>.sig), which may be present when 'latest' is a manifest list.
        """
        container_repo = getattr(settings.container_repo.registries, repo_key)

        to_clean = []

        @request.addfinalizer
        def clean_repos():
            for repo in to_clean:
                try:
                    repo.delete(synchronous=False)
                except Exception:
                    logger.exception(f'Exception cleaning up docker repo:\n{repo}')

        for docker_repo_name in container_repo.repos_to_sync:
            repo_options = dict(
                content_type='docker',
                docker_upstream_name=docker_repo_name,
                name=gen_string('alpha'),
                upstream_username=container_repo.username,
                upstream_password=container_repo.password,
                url=container_repo.url,
                include_tags=['latest'],
            )
            repo_options['organization'] = module_org
            repo_options['product'] = module_product

            repo = module_target_sat.api.Repository(**repo_options).create()
            to_clean.append(repo)

            for field in 'name', 'docker_upstream_name', 'content_type', 'upstream_username':
                assert getattr(repo, field) == repo_options[field]
            repo.sync(timeout=600)
            synced_repo = repo.read()
            assert synced_repo.content_counts['docker_manifest'] >= 1
            synced_tags = [
                t.name
                for t in module_target_sat.api.DockerTag().search(
                    query={'repository_id': repo.id, 'per_page': '999'}
                )
            ]
            assert 'latest' in synced_tags, f"'latest' tag missing from synced tags: {synced_tags}"
            # Since pulp-container 2.27.9, companion cosign sig tags may be correctly synced
            # alongside the whitelisted manifest list tags (pulp#2096). Any tag beyond 'latest'
            # must be a sig companion (sha256-<hash>.sig); other sources may have none.
            assert all(
                re.match(r'^sha256-[a-f0-9]+\.sig$', name)
                for name in synced_tags
                if name != 'latest'
            ), f"Unexpected non-sig tags synced alongside 'latest': {synced_tags}"


class TestPythonRepository:
    """Specific tests for Python Repositories"""

    @pytest.mark.parametrize(
        'repo_options',
        **parametrized(
            [{'content_type': constants.REPO_TYPE['python'], 'url': settings.repos.python.pypi.url}]
        ),
        indirect=True,
    )
    def test_positive_sync(self, repo, target_sat):
        """Check python repository can be synced.

        :id: e521a7a4-2502-4fe2-b297-a13fc99e679f

        :BlockedBy: SAT-36514

        :steps:
            1. Sync python repo

        :expectedresults: Python repo is synced

        :CaseImportance: Critical

        :CaseAutomation: Automated
        """
        repo.sync()

    @pytest.mark.parametrize(
        'repo_options',
        [
            {
                'content_type': constants.REPO_TYPE['python'],
                'url': 'https://pypi.org',
                'download_policy': policy,
                'generic_remote_options': '{"includes":["pulp-python"]}',
            }
            for policy in constants.DOWNLOAD_POLICIES
        ],
        indirect=True,
        ids=lambda x: x['download_policy'],
    )
    def test_positive_create_with_download_policy(self, repo_options, repo):
        """Create Python repositories with available download policies.

        :id: 08ca23cd-cb5f-458b-b769-f59923e19eb0

        :parametrized: yes

        :Verifies: SAT-36510

        :BlockedBy: SAT-36514

        :steps:
            1. Create a Python repo with each download policy (on_demand, immediate)

        :expectedresults: Python repo is created with the specified download policy
        """
        assert repo.download_policy == repo_options['download_policy']

    def test_positive_download_policy_lifecycle(self, module_org, module_product, target_sat):
        """Verify the default and updated download policies through Python repository syncs.

        :id: da18fdfc-20df-4d95-bfb9-ecca9275fe4f

        :Verifies: SAT-36510

        :BlockedBy: SAT-36514

        :steps:
            1. Create a Python repo without specifying a download policy.
            2. Sync the repository and verify that its Pulp remote uses the default policy.
               -> Specify shelf-reader in the includes to limit the number of synced packages.
            3. Update the repository to the other supported download policy.
            4. Sync the repository again and verify that its Pulp remote uses the new policy.

        :expectedresults: The Python repo syncs successfully with both the default and updated
            download policies.

        :CaseImportance: Critical
        """
        default_dl_policy = target_sat.api.Setting().search(
            query={'search': 'name=default_download_policy'}
        )
        assert default_dl_policy
        default_policy = default_dl_policy[0].value
        updated_policy = 'on_demand' if default_policy == 'immediate' else 'immediate'

        repo = target_sat.api.Repository(
            content_type=constants.REPO_TYPE['python'],
            includes=['shelf-reader'],
            organization=module_org,
            product=module_product,
            url=settings.repos.python.pypi.url,
        ).create()
        assert repo.download_policy == default_policy

        repo.sync()
        repo = repo.read()
        assert repo.content_counts['python_package'] > 0

        remote_href = target_sat.execute(
            f'echo "::Katello::Repository.find({repo.id}).remote_href" | foreman-rake console'
        ).stdout.split('"')[1]
        remote = target_sat.pulp_api(remote_href)
        assert remote['policy'] == default_policy

        repo.download_policy = updated_policy
        repo = repo.update(['download_policy'])
        assert repo.download_policy == updated_policy

        repo.sync()
        repo = repo.read()
        assert repo.content_counts['python_package'] > 0

        remote = target_sat.pulp_api(remote_href)
        assert remote['policy'] == updated_policy

    @staticmethod
    def _synced_packages(repo, target_sat):
        """Return a set of (name, package_type) pairs synced into the repository.

        Katello only reports an aggregate python_package count, so the individual units are
        listed to tell apart which projects and distribution types were synced. Nailgun has
        no python_packages() yet, so the endpoint is requested directly.
        """
        response = client.get(
            f'{target_sat.url}/katello/api/repositories/{repo.id}/python_packages',
            **target_sat.nailgun_cfg.get_client_kwargs(),
        )
        response.raise_for_status()
        return {
            (pkg['name'], pkg['additional_metadata']['package_type'])
            for pkg in response.json()['results']
        }

    def test_positive_sync_with_includes(self, module_org, module_product, target_sat):
        """Sync a Python repository restricted to a subset of the upstream projects.

        :id: 3871fbf9-0264-4c5b-8c40-571aa8bc77a3

        :BlockedBy: SAT-36514

        :steps:
            1. Create a Python repo that includes a single upstream project.
            2. Sync the repository.
            3. Read the synced units from Pulp.

        :expectedresults: Only the included project is synced, although the upstream URL
            offers more of them.

        :CaseImportance: Critical
        """
        repo = target_sat.api.Repository(
            content_type=constants.REPO_TYPE['python'],
            includes=['shelf-reader'],
            organization=module_org,
            product=module_product,
            url=settings.repos.python.pypi.url,
        ).create()

        repo.sync()
        repo = repo.read()
        assert repo.content_counts['python_package'] > 0

        synced_names = {name for name, _ in self._synced_packages(repo, target_sat)}
        assert synced_names == {'shelf-reader'}, (
            f'Expected only the included project to be synced, got: {synced_names}'
        )

    def test_positive_sync_with_excludes(self, module_org, module_product, target_sat):
        """Sync a Python repository that excludes one of the included projects.

        :id: 7ac276de-ed04-4ac2-a606-e5c7aae33d38

        :BlockedBy: SAT-36514

        :steps:
            1. Create a Python repo including two upstream projects and excluding one of them.
            2. Sync the repository.
            3. Read the synced units from Pulp.

        :expectedresults: The excluded project is not synced, the remaining one is.

        :CaseImportance: Critical
        """
        repo = target_sat.api.Repository(
            content_type=constants.REPO_TYPE['python'],
            includes=['shelf-reader', 'celery'],
            excludes=['celery'],
            organization=module_org,
            product=module_product,
            url=settings.repos.python.pypi.url,
        ).create()

        repo.sync()
        repo = repo.read()
        assert repo.content_counts['python_package'] > 0

        synced_names = {name for name, _ in self._synced_packages(repo, target_sat)}
        assert synced_names == {'shelf-reader'}, (
            f'Expected the excluded project to be filtered out, got: {synced_names}'
        )

    def test_positive_sync_with_package_types(self, module_org, module_product, target_sat):
        """Sync a Python repository restricted to a single distribution package type.

        :id: fda8be23-fc48-42f1-b1a5-bfba06732e82

        :BlockedBy: SAT-36514

        :steps:
            1. Create a Python repo for a project that upstream offers as both an sdist and a
               bdist_wheel, restricted to sdist only.
            2. Sync the repository.
            3. Read the synced units from Pulp.

        :expectedresults: Only the sdist distribution is synced, the wheel is filtered out.

        :CaseImportance: High
        """
        repo = target_sat.api.Repository(
            content_type=constants.REPO_TYPE['python'],
            includes=['shelf-reader'],
            package_types=['sdist'],
            organization=module_org,
            product=module_product,
            url=settings.repos.python.pypi.url,
        ).create()

        repo.sync()
        repo = repo.read()
        assert repo.content_counts['python_package'] > 0

        synced_types = {pkg_type for _, pkg_type in self._synced_packages(repo, target_sat)}
        assert synced_types == {'sdist'}, (
            f'Expected only sdist distributions to be synced, got: {synced_types}'
        )

    @pytest.mark.rhel_ver_match([settings.content_host.default_rhel_version])
    def test_positive_install_package_on_host(
        self, module_org, module_product, rhel_contenthost, target_sat
    ):
        """Install a Python package on a host from a synced Python repository.

        :id: f6cf284e-2e3f-4dbf-a237-1ea7ded9438b

        :BlockedBy: SAT-36514

        :steps:
            1. Create and sync a Python repo providing the pytz project.
            2. Install pip on a host and add the Satellite CA to its trust store.
            3. Point pip at the repository's PyPI index, install the package and import it.

        :expectedresults: The package is installed on the host from the Satellite-hosted
            index over a verified TLS connection, and is importable.

        :CaseImportance: High
        """
        repo = target_sat.api.Repository(
            content_type=constants.REPO_TYPE['python'],
            includes=['pytz'],
            organization=module_org,
            product=module_product,
            url=settings.repos.python.pypi.url,
        ).create()

        repo.sync()
        repo = repo.read()
        assert repo.content_counts['python_package'] > 0

        # The PEP 503 index lives under /pypi/, not under the /pulp/content/ path that
        # serves the artifacts themselves.
        index_url = (
            f'{target_sat.url}/pypi/{module_org.label}/Library/custom/'
            f'{module_product.read().label}/{repo.label}/simple/'
        )

        # A freshly deployed host carries no enabled repositories, so pip has to come from
        # the base OS repos before it can be pointed at Satellite.
        rhel_contenthost.create_custom_repos(
            **getattr(settings.repos, f'rhel{rhel_contenthost.os_version.major}_os')
        )
        assert rhel_contenthost.execute('dnf install -y python3-pip').status == 0

        # Trust the Satellite CA so the index is fetched over a verified TLS connection.
        # pip ships its own certifi bundle, so point it at the system store explicitly.
        ca_trust = rhel_contenthost.execute(
            'curl -o /etc/pki/ca-trust/source/anchors/katello-server-ca.crt '
            f'http://{target_sat.hostname}/pub/katello-server-ca.crt && update-ca-trust extract'
        )
        assert ca_trust.status == 0, f'Failed to trust the Satellite CA: {ca_trust.stderr}'

        # Install into an empty directory so pip has to fetch from the index rather than
        # report an already-satisfied requirement from the host's site-packages.
        install_dir = '/tmp/python_repo_install'
        assert rhel_contenthost.execute(f'rm -rf {install_dir}').status == 0

        result = rhel_contenthost.execute(
            f'pip3 install --target {install_dir} --no-cache-dir --index-url {index_url} '
            '--cert /etc/pki/tls/certs/ca-bundle.crt pytz'
        )
        assert result.status == 0, f'pip install failed: {result.stderr}'
        assert 'Downloading' in result.stdout, (
            f'Expected the package to be downloaded from the index, got: {result.stdout}'
        )

        assert (
            rhel_contenthost.execute(f'PYTHONPATH={install_dir} python3 -c "import pytz"').status
            == 0
        )
