"""Tests for the Docker feature.

:Requirement: Docker

:CaseAutomation: Automated

:CaseImportance: High

"""

from contextlib import ExitStack
from random import choice, randint, shuffle

from fauxfactory import gen_string, gen_url
import pytest
from requests.exceptions import HTTPError

from robottelo.config import settings
from robottelo.utils.datafactory import (
    generate_strings_list,
    invalid_docker_upstream_names,
    parametrized,
    valid_docker_repository_names,
    valid_docker_upstream_names,
)

DOCKER_PROVIDER = 'Docker'
FEDORA_REGISTRY = 'registry.fedoraproject.org'


def _create_repository(module_target_sat, product, name=None, upstream_name=None):
    """Create a Docker-based repository.

    :param product: A ``Product`` object.
    :param str name: Name for the repository. If ``None`` then a random
        value will be generated.
    :param str upstream_name: A valid name of an existing upstream repository.
        If ``None`` then defaults to settings.container.upstream_name.
    :return: A ``Repository`` object.
    """
    if name is None:
        name = choice(generate_strings_list(15, ['numeric', 'html']))
    if upstream_name is None:
        upstream_name = settings.container.upstream_name
    repo = module_target_sat.api.Repository(
        content_type='docker',
        docker_upstream_name=upstream_name,
        name=name,
        product=product,
        url=settings.container.registry_hub,
    ).create()
    module_target_sat.wait_for_tasks(
        search_query='Actions::Katello::Repository::MetadataGenerate'
        f' and resource_id = {repo.id}'
        ' and resource_type = Katello::Repository',
        max_tries=6,
        search_rate=10,
    )
    return repo


@pytest.fixture
def repo(module_product, module_target_sat):
    """Create a single repository."""
    repo = _create_repository(module_target_sat, module_product)
    module_target_sat.wait_for_tasks(
        search_query='Actions::Katello::Repository::MetadataGenerate'
        f' and resource_id = {repo.id}'
        ' and resource_type = Katello::Repository',
        max_tries=6,
        search_rate=10,
    )
    return repo


@pytest.fixture
def repos(module_product, module_target_sat):
    """Create and return a list of repositories."""
    return [_create_repository(module_target_sat, module_product) for _ in range(randint(2, 5))]


@pytest.fixture
def content_view(module_org, module_target_sat):
    """Create a content view."""
    return module_target_sat.api.ContentView(composite=False, organization=module_org).create()


@pytest.fixture
def content_view_with_repo(content_view, repo):
    """Assign a docker-based repository to a content view."""
    content_view.repository = [repo]
    return content_view.update(['repository'])


@pytest.fixture
def content_view_publish_promote(content_view_with_repo, module_lce):
    """Publish and promote a new content view version into the lifecycle environment."""
    cv = content_view_with_repo
    cv.publish()

    cvv = cv.read().version[0].read()
    cvv.promote(data={'environment_ids': module_lce.id, 'force': False})

    return cv.read()


@pytest.fixture
def content_view_version(content_view_publish_promote):
    return content_view_publish_promote.version[0].read()


class TestDockerRepository:
    """Tests specific to performing CRUD methods against ``Docker``
    repositories.

    :CaseComponent: Repositories

    :team: Phoenix
    """

    @pytest.mark.parametrize('name', **parametrized(valid_docker_repository_names()))
    def test_positive_create_with_name(self, module_product, name, module_target_sat):
        """Create one Docker-type repository

        :id: 3360aab2-74f3-4f6e-a083-46498ceacad2

        :parametrized: yes

        :expectedresults: A repository is created with a Docker upstream
            repository.

        :CaseImportance: Critical
        """
        repo = _create_repository(module_target_sat, module_product, name)
        assert repo.name == name
        assert repo.docker_upstream_name == settings.container.upstream_name
        assert repo.content_type == 'docker'

    @pytest.mark.parametrize('upstream_name', **parametrized(valid_docker_upstream_names()))
    def test_positive_create_with_upstream_name(
        self, module_product, upstream_name, module_target_sat
    ):
        """Create a Docker-type repository with a valid docker upstream
        name

        :id: 742a2118-0ab2-4e63-b978-88fe9f52c034

        :parametrized: yes

        :expectedresults: A repository is created with the specified upstream
            name.

        :CaseImportance: Critical
        """
        repo = _create_repository(module_target_sat, module_product, upstream_name=upstream_name)
        assert repo.docker_upstream_name == upstream_name
        assert repo.content_type == 'docker'

    @pytest.mark.parametrize('upstream_name', **parametrized(invalid_docker_upstream_names()))
    def test_negative_create_with_invalid_upstream_name(
        self, module_product, upstream_name, module_target_sat
    ):
        """Create a Docker-type repository with a invalid docker
        upstream name.

        :id: 2c5abb4a-e50b-427a-81d2-57eaf8f57a0f

        :parametrized: yes

        :expectedresults: A repository is not created and a proper error is
            raised.

        :CaseImportance: Critical
        """
        with pytest.raises(HTTPError):
            _create_repository(module_target_sat, module_product, upstream_name=upstream_name)

    def test_positive_create_repos_using_same_product(self, module_product, module_target_sat):
        """Create multiple Docker-type repositories

        :id: 4a6929fc-5111-43ff-940c-07a754828630

        :expectedresults: Multiple docker repositories are created with a
            Docker upstream repository and they all belong to the same product.

        """
        for _ in range(randint(2, 5)):
            repo = _create_repository(module_target_sat, module_product)
            assert repo.id in [repo_.id for repo_ in module_product.read().repository]

    def test_positive_create_repos_using_multiple_products(self, module_org, module_target_sat):
        """Create multiple Docker-type repositories on multiple products

        :id: 5a65d20b-d3b5-4bd7-9c8f-19c8af190558

        :expectedresults: Multiple docker repositories are created with a
            Docker upstream repository and they all belong to their respective
            products.

        """
        for _ in range(randint(2, 5)):
            product = module_target_sat.api.Product(organization=module_org).create()
            for _ in range(randint(2, 3)):
                repo = _create_repository(module_target_sat, product)
                product = product.read()
                assert repo.id in [repo_.id for repo_ in product.repository]

    @pytest.mark.parametrize('new_name', **parametrized(valid_docker_repository_names()))
    def test_positive_update_name(self, repo, new_name):
        """Create a Docker-type repository and update its name.

        :id: 7967e6b5-c206-4ad0-bcf5-64a7ce85233b

        :parametrized: yes

        :expectedresults: A repository is created with a Docker upstream
            repository and that its name can be updated.

        :CaseImportance: Critical
        """
        repo.name = new_name
        repo = repo.update()
        assert repo.name == new_name

    def test_positive_update_upstream_name(self, repo):
        """Create a Docker-type repository and update its upstream name.

        :id: 4e2fb78d-0b6a-4455-8869-8eaf9d4a61b0

        :expectedresults: A repository is created with a Docker upstream
            repository and that its upstream name can be updated.

        :CaseImportance: Critical
        """
        assert repo.docker_upstream_name == settings.container.upstream_name

        # Update the repository upstream name
        new_upstream_name = 'fedora/ssh'
        repo.docker_upstream_name = new_upstream_name
        repo = repo.update()
        assert repo.docker_upstream_name == new_upstream_name

    def test_positive_update_url(self, repo):
        """Create a Docker-type repository and update its URL.

        :id: 6a588e65-bf1d-4ca9-82ce-591f9070215f

        :expectedresults: A repository is created with a Docker upstream
            repository and that its URL can be updated.

        :BZ: 1489322
        """
        assert repo.url == settings.container.registry_hub

        # Update the repository URL
        new_url = gen_url()
        repo.url = new_url
        repo = repo.update()
        assert repo.url == new_url
        assert repo.url != settings.container.registry_hub

    def test_positive_delete(self, repo):
        """Create and delete a Docker-type repository

        :id: 92df93cb-9de2-40fa-8451-b8c1ba8f45be

        :expectedresults: A repository is created with a Docker upstream
            repository and then deleted.

        :CaseImportance: Critical
        """
        # Delete it
        repo.delete()
        with pytest.raises(HTTPError):
            repo.read()

    def test_positive_delete_random_repo(self, module_org, module_target_sat):
        """Create Docker-type repositories on multiple products and
        delete a random repository from a random product.

        :id: cbc2792d-cf81-41f7-8889-001a27e4dd66

        :expectedresults: Random repository can be deleted from random product
            without altering the other products.
        """
        repos = []
        products = [
            module_target_sat.api.Product(organization=module_org).create()
            for _ in range(randint(2, 5))
        ]
        for product in products:
            repo = _create_repository(module_target_sat, product)
            assert repo.content_type == 'docker'
            repos.append(repo)

        # Delete a random repository
        shuffle(repos)
        repo = repos.pop()
        repo.delete()
        with pytest.raises(HTTPError):
            repo.read()

        # Check if others repositories are not touched
        for repo in repos:
            repo = repo.read()
            assert repo.product.id in [prod.id for prod in products]


class TestDockerContentView:
    """Tests specific to using ``Docker`` repositories with Content Views.

    :CaseComponent: ContentViews

    :team: Artemis
    """

    def test_positive_add_synced_docker_repo(self, module_org, module_product, module_target_sat):
        """Create and sync a Docker-type repository

        :id: 3c7d6f17-266e-43d3-99f8-13bf0251eca6

        :expectedresults: A repository is created with a Docker repository and
            it is synchronized.
        """
        repo = _create_repository(module_target_sat, module_product)
        repo.sync(timeout=600)
        repo = repo.read()
        assert repo.content_counts['docker_manifest'] > 0

        # Create content view and associate docker repo
        content_view = module_target_sat.api.ContentView(
            composite=False, organization=module_org
        ).create()
        content_view.repository = [repo]
        content_view = content_view.update(['repository'])
        assert repo.id in [repo_.id for repo_ in content_view.repository]

    def test_positive_add_docker_repos_to_ccv(self, module_org, module_target_sat):
        """Add multiple Docker-type repositories to a composite
        content view.

        :id: 3824ccae-fb59-4f63-a1ab-a4f2419fcadd

        :expectedresults: One repository is created with a Docker upstream
            repository and the product is added to a random number of content
            views which are then added to a composite content view.
        """
        cv_versions = []
        product = module_target_sat.api.Product(organization=module_org).create()
        for _ in range(randint(2, 5)):
            # Create content view and associate docker repo
            content_view = module_target_sat.api.ContentView(
                composite=False, organization=module_org
            ).create()
            repo = _create_repository(module_target_sat, product)
            content_view.repository = [repo]
            content_view = content_view.update(['repository'])
            assert repo.id in [repo_.id for repo_ in content_view.repository]

            # Publish it and grab its version ID (there should be one version)
            content_view.publish()
            content_view = content_view.read()
            cv_versions.append(content_view.version[0])

        # Create composite content view and associate content view to it
        comp_content_view = module_target_sat.api.ContentView(
            composite=True, organization=module_org
        ).create()
        for cv_version in cv_versions:
            comp_content_view.component.append(cv_version)
            comp_content_view = comp_content_view.update(['component'])
            assert cv_version.id in [component.id for component in comp_content_view.component]

    def test_positive_publish_with_docker_repo_composite(self, module_org, module_target_sat):
        """Add Docker-type repository to composite content view and
        publish it once.

        :id: 103ebee0-1978-4fc5-a11e-4dcdbf704185

        :expectedresults: One repository is created with an upstream repository
            and the product is added to a content view which is then published
            only once and then added to a composite content view which is also
            published only once.

        :BZ: 1217635
        """
        repo = _create_repository(
            module_target_sat, module_target_sat.api.Product(organization=module_org).create()
        )
        content_view = module_target_sat.api.ContentView(
            composite=False, organization=module_org
        ).create()
        content_view.repository = [repo]
        content_view = content_view.update(['repository'])
        assert repo.id in [repo_.id for repo_ in content_view.repository]

        # Not published yet?
        content_view = content_view.read()
        assert content_view.last_published is None
        assert float(content_view.next_version) == 1.0

        # Publish it and check that it was indeed published.
        content_view.publish()
        content_view = content_view.read()
        assert content_view.last_published is not None
        assert float(content_view.next_version) > 1.0

        # Create composite content view…
        comp_content_view = module_target_sat.api.ContentView(
            composite=True, organization=module_org
        ).create()
        comp_content_view.component = [content_view.version[0]]
        comp_content_view = comp_content_view.update(['component'])
        assert content_view.version[0].id in [
            component.id for component in comp_content_view.component
        ]
        # … publish it…
        comp_content_view.publish()
        # … and check that it was indeed published
        comp_content_view = comp_content_view.read()
        assert comp_content_view.last_published is not None
        assert float(comp_content_view.next_version) > 1.0

    def test_positive_promote_multiple_with_docker_repo(self, module_org, module_target_sat):
        """Add Docker-type repository to content view and publish it.
        Then promote it to multiple available lifecycle-environments.

        :id: 7b0cbc95-5f63-47f3-9048-e6917078be73

        :expectedresults: Docker-type repository is promoted to content view
            found in the specific lifecycle-environments.
        """
        repo = _create_repository(
            module_target_sat, module_target_sat.api.Product(organization=module_org).create()
        )

        content_view = module_target_sat.api.ContentView(
            composite=False, organization=module_org
        ).create()
        content_view.repository = [repo]
        content_view = content_view.update(['repository'])
        assert [repo.id] == [repo_.id for repo_ in content_view.repository]

        content_view.publish()
        cvv = content_view.read().version[0]
        assert len(cvv.read().environment) == 1

        for i in range(1, randint(3, 6)):
            lce = module_target_sat.api.LifecycleEnvironment(organization=module_org).create()
            cvv.promote(data={'environment_ids': lce.id, 'force': False})
            assert len(cvv.read().environment) == i + 1

    @pytest.mark.upgrade
    def test_positive_promote_multiple_with_docker_repo_composite(
        self, module_org, module_target_sat
    ):
        """Add Docker-type repository to content view and publish it.
        Then add that content view to composite one. Publish and promote that
        composite content view to the multiple available lifecycle-environments

        :id: 91ac0f4a-8974-47e2-a1d6-7d734aa4ad46

        :expectedresults: Docker-type repository is promoted to content view
            found in the specific lifecycle-environments.
        """
        repo = _create_repository(
            module_target_sat, module_target_sat.api.Product(organization=module_org).create()
        )
        content_view = module_target_sat.api.ContentView(
            composite=False, organization=module_org
        ).create()
        content_view.repository = [repo]
        content_view = content_view.update(['repository'])
        assert [repo.id] == [repo_.id for repo_ in content_view.repository]

        content_view.publish()
        cvv = content_view.read().version[0].read()

        comp_content_view = module_target_sat.api.ContentView(
            composite=True, organization=module_org
        ).create()
        comp_content_view.component = [cvv]
        comp_content_view = comp_content_view.update(['component'])
        assert cvv.id == comp_content_view.component[0].id

        comp_content_view.publish()
        comp_cvv = comp_content_view.read().version[0]
        assert len(comp_cvv.read().environment) == 1

        for i in range(1, randint(3, 6)):
            lce = module_target_sat.api.LifecycleEnvironment(organization=module_org).create()
            comp_cvv.promote(data={'environment_ids': lce.id, 'force': False})
            assert len(comp_cvv.read().environment) == i + 1


class TestContainerContentViewPathOverlap:
    """Test overlapping container registry paths in content views.

    :CaseComponent: ContentViews

    :team: Artemis
    """

    @pytest.fixture(scope='class')
    def class_parent_child_repositories(cls, module_product, module_target_sat):
        """Create repositories with parent and child upstream repository paths."""
        parent_path = gen_string('alpha').lower()
        repos = []
        with ExitStack() as cleanup:
            for path in (parent_path, f'{parent_path}/child'):
                repo = _create_repository(
                    module_target_sat, module_product, name=gen_string('alpha'), upstream_name=path
                )
                repos.append(repo)
                cleanup.callback(
                    repo.delete_with_args, data={'remove_from_content_view_versions': True}
                )
            yield parent_path, repos

    def test_negative_registry_name_pattern_results_in_child_publish_then_promote(
        self, module_org, class_parent_child_repositories, module_target_sat
    ):
        """Publish a content view, then promote it to an environment with overlapping paths.

        :id: 004a527a-388c-458d-9e27-b74932c46393

        :steps:
            1. Create a content view containing two container repositories with upstream repository names that
               form a parent and child path.
            2. Set the destination lifecycle environment registry name pattern to use upstream repository names.
            3. Publish the content view to Library.
            4. Promote the published version to the destination lifecycle environment.

        :expectedresults: Publishing creates a new content view version. Promotion returns HTTP 409 and includes both
            paths in the error. The content view version has no destination association and its last event is publish.
            The destination lifecycle environment contains no repositories.
        """
        api = module_target_sat.api
        parent_path, repos = class_parent_child_repositories
        cv = api.ContentView(organization=module_org, repository=repos).create()
        destination = api.LifecycleEnvironment(
            organization=module_org, registry_name_pattern='<%= repository.docker_upstream_name %>'
        ).create()

        cv.publish()
        versions = cv.read().version
        assert len(versions) == 1
        version = versions[0]
        with pytest.raises(HTTPError) as error:
            version.promote(data={'environment_ids': [destination.id]})
        response = error.value.response
        assert response.status_code == 409
        message = response.json()['errors'][0]
        parent = f"'{parent_path}' for repository '{repos[0].name}'"
        child = f"'{parent_path}/child' for repository '{repos[1].name}'"
        assert (
            f'Distribution path {parent} overlaps path {child}' in message
            or f'Distribution path {child} overlaps path {parent}' in message
        ), message

        after_conflict = version.read_json()
        assert destination.id not in {
            entry['environment_id'] for entry in after_conflict['content_view_environments']
        }
        assert after_conflict['last_event']['action'] == 'publish'
        assert api.Repository().search(query={'environment_id': destination.id}) == []

    def test_negative_registry_name_pattern_results_in_child_combined_publish_and_promote(
        self, module_org, class_parent_child_repositories, module_target_sat
    ):
        """Publish a content view with a promotion destination whose registry paths overlap.

        :id: aaf2b6ff-9331-4c5f-9ab3-281350a85ffe

        :steps:
            1. Create a content view containing two container repositories with upstream repository names that
               form a parent and child path.
            2. Set the destination lifecycle environment registry name pattern to use upstream repository names.
            3. Publish and promote the content view to the destination lifecycle environment.

        :expectedresults: The call returns HTTP 409 and includes both paths in the error. The content view version has
            no destination association and its last event is publish. The destination lifecycle environment contains no
            repositories.
        """
        api = module_target_sat.api
        parent_path, repos = class_parent_child_repositories
        cv = api.ContentView(organization=module_org, repository=repos).create()
        destination = api.LifecycleEnvironment(
            organization=module_org, registry_name_pattern='<%= repository.docker_upstream_name %>'
        ).create()

        with pytest.raises(HTTPError) as error:
            cv.publish(data={'environment_ids': [destination.id]})
        response = error.value.response
        assert response.status_code == 409
        message = response.json()['errors'][0]
        parent = f"'{parent_path}' for repository '{repos[0].name}'"
        child = f"'{parent_path}/child' for repository '{repos[1].name}'"
        assert (
            f'Distribution path {parent} overlaps path {child}' in message
            or f'Distribution path {child} overlaps path {parent}' in message
        ), message

        after_conflict = cv.read()
        assert after_conflict.version == []
        assert destination.id not in {env.id for env in after_conflict.environment}
        assert api.Repository().search(query={'environment_id': destination.id}) == []
        assert cv.history() == []

    def test_negative_update_registry_name_pattern_results_in_child(
        self, module_org, class_parent_child_repositories, module_target_sat
    ):
        """Update a populated lifecycle environment's pattern such that registry paths would overlap.

        :id: 2de29cd9-bae7-459b-8cba-77b6f547132c

        :steps:
            1. Create a content view containing two container repositories with upstream repository names that
               form a parent and child path.
            2. Set the destination lifecycle environment registry name pattern to a valid schema.
            3. Publish and promote the content view to the destination lifecycle environment.
            4. Update the destination repository name pattern to use upstream repository names.

        :expectedresults: The update returns HTTP 422 with both paths in the registry_name_pattern error. The
            destination retains the pattern that uses repository labels afterward.
        """
        api = module_target_sat.api
        parent_path, repos = class_parent_child_repositories
        cv = api.ContentView(organization=module_org, repository=repos).create()
        original_pattern = '<%= lifecycle_environment.label %>/<%= repository.label %>'
        destination = api.LifecycleEnvironment(
            organization=module_org, registry_name_pattern=original_pattern
        ).create()

        cv.publish()
        version = cv.read().version[0]
        version.promote(data={'environment_ids': [destination.id]})
        associations = version.read_json()['content_view_environments']
        assert [entry['environment_id'] for entry in associations].count(destination.id) == 1

        destination.registry_name_pattern = '<%= repository.docker_upstream_name %>'
        with pytest.raises(HTTPError) as error:
            destination.update(['registry_name_pattern'])
        response = error.value.response
        assert response.status_code == 422
        message = response.json()['errors']['registry_name_pattern'][0]
        parent = f"'{parent_path}' for repository '{repos[0].name}'"
        child = f"'{parent_path}/child' for repository '{repos[1].name}'"
        assert (
            f'Distribution path {parent} overlaps path {child}' in message
            or f'Distribution path {child} overlaps path {parent}' in message
        ), message

        assert destination.read().registry_name_pattern == original_pattern

    def test_negative_promote_composite_with_parent_child_container_paths(
        self, module_org, class_parent_child_repositories, module_target_sat
    ):
        """Publish a composite content view, then promote it to an environment with overlapping paths.

        :id: 48cc2d58-7d64-45dd-8fe3-6ab7172bfac6

        :steps:
            1. Publish a content view containing two container repositories whose upstream repository names form a
               parent and child path.
            2. Create a composite content view containing that component version and publish it to Library.
            3. Set the destination lifecycle environment's registry name pattern to use upstream repository names.
            4. Promote the published composite version to the destination lifecycle environment.

        :expectedresults: Promotion returns HTTP 409 and includes both paths in the error. The composite version has no
            destination association and its last event is publish. The destination lifecycle environment contains no
            repositories.
        """
        api = module_target_sat.api
        parent_path, repos = class_parent_child_repositories
        component = api.ContentView(organization=module_org, repository=repos).create()
        component.publish()
        composite = api.ContentView(
            organization=module_org, composite=True, component=[component.read().version[0]]
        ).create()
        composite.publish()
        version = composite.read().version[0]
        destination = api.LifecycleEnvironment(
            organization=module_org, registry_name_pattern='<%= repository.docker_upstream_name %>'
        ).create()

        with pytest.raises(HTTPError) as error:
            version.promote(data={'environment_ids': [destination.id]})
        response = error.value.response
        assert response.status_code == 409
        message = response.json()['errors'][0]
        parent = f"'{parent_path}' for repository '{repos[0].name}'"
        child = f"'{parent_path}/child' for repository '{repos[1].name}'"
        assert (
            f'Distribution path {parent} overlaps path {child}' in message
            or f'Distribution path {child} overlaps path {parent}' in message
        ), message

        after_conflict = version.read_json()
        assert destination.id not in {
            entry['environment_id'] for entry in after_conflict['content_view_environments']
        }
        assert after_conflict['last_event']['action'] == 'publish'
        assert api.Repository().search(query={'environment_id': destination.id}) == []


class TestDockerActivationKey:
    """Tests specific to adding ``Docker`` repositories to Activation Keys.

    :CaseComponent: ActivationKeys

    :team: Atlas
    """

    def test_positive_add_docker_repo_cv(
        self, module_lce, module_org, repo, content_view_publish_promote, module_target_sat
    ):
        """Add Docker-type repository to a non-composite content view
        and publish it. Then create an activation key and associate it with the
        Docker content view.

        :id: ce4ae928-49c7-4782-a032-08885050dd83

        :expectedresults: Docker-based content view can be added to activation
            key
        """
        content_view = content_view_publish_promote
        cvenv_id = module_target_sat.api_factory.get_cvenv_id(content_view, module_lce)
        ak = module_target_sat.api.ActivationKey(
            content_view_environment_ids=[cvenv_id], organization=module_org
        ).create()
        assert ak.content_view.id == content_view.id
        assert ak.content_view.read().repository[0].id == repo.id

    def test_positive_remove_docker_repo_cv(
        self, module_org, module_lce, content_view_publish_promote, module_target_sat
    ):
        """Create an activation key and associate it with the Docker content view. Then remove
        this content view from the activation key.

        :id: 6a887a67-6700-47ac-9230-deaa0e382f22

        :expectedresults: Docker-based content view can be added and then
            removed from the activation key.

        """
        content_view = content_view_publish_promote
        cvenv_id = module_target_sat.api_factory.get_cvenv_id(content_view, module_lce)
        ak = module_target_sat.api.ActivationKey(
            content_view_environment_ids=[cvenv_id], organization=module_org
        ).create()
        assert ak.content_view.id == content_view.id
        ak.content_view_environment_ids = []
        assert ak.update(['content_view_environment_ids']).content_view is None

    def test_positive_add_docker_repo_ccv(
        self, content_view_version, module_lce, module_org, module_target_sat
    ):
        """Add Docker-type repository to a non-composite content view and
        publish it. Then add this content view to a composite content view and
        publish it. Create an activation key and associate it with the
        composite Docker content view.

        :id: 2fc8a462-9d91-48bc-8e32-7ff8f769b9e4

        :expectedresults: Docker-based content view can be added to activation
            key
        """
        cvv = content_view_version
        comp_content_view = module_target_sat.api.ContentView(
            composite=True, organization=module_org
        ).create()
        comp_content_view.component = [cvv]
        comp_content_view = comp_content_view.update(['component'])
        assert cvv.id == comp_content_view.component[0].id

        comp_content_view.publish()
        comp_cvv = comp_content_view.read().version[0].read()
        comp_cvv.promote(data={'environment_ids': module_lce.id, 'force': False})

        cvenv_id = module_target_sat.api_factory.get_cvenv_id(comp_content_view, module_lce)
        ak = module_target_sat.api.ActivationKey(
            content_view_environment_ids=[cvenv_id], organization=module_org
        ).create()
        assert ak.content_view.id == comp_content_view.id

    def test_positive_remove_docker_repo_ccv(
        self, module_lce, module_org, content_view_version, module_target_sat
    ):
        """Add Docker-type repository to a non-composite content view
        and publish it. Then add this content view to a composite content view
        and publish it. Create an activation key and associate it with the
        composite Docker content view. Then, remove the composite content view
        from the activation key.

        :id: f3542272-13db-4a49-bc27-d1137172df41

        :expectedresults: Docker-based composite content view can be added and
            then removed from the activation key.
        """
        cvv = content_view_version
        comp_content_view = module_target_sat.api.ContentView(
            composite=True, organization=module_org
        ).create()
        comp_content_view.component = [cvv]
        comp_content_view = comp_content_view.update(['component'])
        assert cvv.id == comp_content_view.component[0].id

        comp_content_view.publish()
        comp_cvv = comp_content_view.read().version[0].read()
        comp_cvv.promote(data={'environment_ids': module_lce.id, 'force': False})

        cvenv_id = module_target_sat.api_factory.get_cvenv_id(comp_content_view, module_lce)
        ak = module_target_sat.api.ActivationKey(
            content_view_environment_ids=[cvenv_id], organization=module_org
        ).create()
        assert ak.content_view.id == comp_content_view.id
        ak.content_view_environment_ids = []
        assert ak.update(['content_view_environment_ids']).content_view is None


class TestPodman:
    """Tests specific to using podman push/pull against the Satellite registry from a
    registered content host.

    :CaseComponent: ContainerImageManagement

    :team: Artemis
    """

    def test_podman_push(self, module_target_sat, module_registered_podman_contenthost, module_org):
        """Push a small and large container image to Pulp, and verify the results

        :id: 488adc49-899e-4739-8bca-0cd255da63ae

        :steps:
            1. Using podman, pull a small and large image from the fedoraproject registry
            2. Push one image to pulp using the /org_label/product_label format
            3. Push the other image to pulp using the /id/org_id/product_id format

        :expectedresults: A docker repository is created for both images. Both images are published in pulp,
            as well as in separate repositories in the given product. All fields on both repositories contain correct information.

        :CaseImportance: High
        """
        SMALL_REPO_NAME = 'arianna'
        LARGE_REPO_NAME = 'fedora'
        # Use a dedicated product to isolate other repos within shared module_product.
        product = module_target_sat.api.Product(organization=module_org).create()
        assert (
            module_registered_podman_contenthost.execute(
                f'podman pull {FEDORA_REGISTRY}/{SMALL_REPO_NAME}'
            ).status
            == 0
        )
        assert (
            module_registered_podman_contenthost.execute(
                f'podman pull {FEDORA_REGISTRY}/{LARGE_REPO_NAME}'
            ).status
            == 0
        )
        small_image_id = module_registered_podman_contenthost.execute(
            f'podman images {FEDORA_REGISTRY}/{SMALL_REPO_NAME}:latest -q'
        )
        assert small_image_id
        large_image_id = module_registered_podman_contenthost.execute(
            f'podman images {FEDORA_REGISTRY}/{LARGE_REPO_NAME}:latest -q'
        )
        assert large_image_id
        # Podman pushes require lowercase org and product labels
        small_repo_cmd = f'{(module_org.label)}/{(product.label)}/{SMALL_REPO_NAME}'.lower()
        large_repo_cmd = f'{(module_org.label)}/{(product.label)}/{LARGE_REPO_NAME}'.lower()
        # Push both repos
        creds = f"{settings.server.admin_username}:{settings.server.admin_password}"
        result = module_registered_podman_contenthost.execute(
            f'podman push --creds {creds} {small_image_id.stdout.strip()} {module_target_sat.hostname}/{small_repo_cmd}'
        )
        assert result.status == 0, result.stderr

        result = module_registered_podman_contenthost.execute(
            f'podman push --creds {creds} {large_image_id.stdout.strip()} {module_target_sat.hostname}/{large_repo_cmd}'
        )
        assert result.status == 0, result.stderr

        # Verify both images were pushed as container-push repositories under the product
        product_repos = [
            module_target_sat.api.Repository(id=repo.id).read()
            for repo in product.read().repository
        ]
        assert {repo.name for repo in product_repos} == {SMALL_REPO_NAME, LARGE_REPO_NAME}
        assert all(repo.is_container_push for repo in product_repos)
        assert all(repo.label == repo.name for repo in product_repos)

    def test_cv_podman(
        self,
        module_target_sat,
        module_registered_podman_contenthost,
        module_product,
        module_org,
        module_lce,
    ):
        """Push a container image to Pulp and perform various Content View actions with it

        :id: e68add27-c7f3-40d7-a149-feedbf5b16cb

        :steps:
            1. Using podman, pull an image from the fedoraproject registry and publish it to pulp
            2. Add this image to a Content View
            3. Publish and Promote the CV

        :expectedresults: Podman published images can be added to a CV, and that CV can be published
            and promoted successfully. You can filter podman repositories in a CV, and you can also delete
            podman repositories and CVs will work properly.

        :CaseImportance: High
        """
        REPO_NAME = 'fedora'
        assert (
            module_registered_podman_contenthost.execute(
                f'podman pull {FEDORA_REGISTRY}/{REPO_NAME}'
            ).status
            == 0
        )
        large_image_id = module_registered_podman_contenthost.execute(
            f'podman images {FEDORA_REGISTRY}/{REPO_NAME}:latest -q'
        )
        assert large_image_id
        large_repo_cmd = f'{(module_org.label)}/{(module_product.label)}/{REPO_NAME}'.lower()

        creds = f"{settings.server.admin_username}:{settings.server.admin_password}"
        result = module_registered_podman_contenthost.execute(
            f'podman push --creds {creds} {large_image_id.stdout.strip()} {module_target_sat.hostname}/{large_repo_cmd}'
        )
        assert result.status == 0, result.stderr

        # Read the repo by the name we just pushed rather than by position, since sibling
        # test classes seed the shared module_product with their own repos.
        product_repos = [
            module_target_sat.api.Repository(id=r.id).read()
            for r in module_product.read().repository
        ]
        repo = next(r for r in product_repos if r.name == REPO_NAME)
        # Create a CV and add Podman repo to it, then publish
        cv = module_target_sat.api.ContentView(organization=module_org.id).create()
        cv.repository = [repo]
        cv = cv.update(['repository'])
        cv.publish()
        cv = cv.read()
        cvv = cv.version[0].read()
        cvv.promote(data={'environment_ids': module_lce.id})
        cvv_repo = cv.repository[0].read()
        assert cvv_repo.id == repo.id
        assert cvv.docker_tag_count == 1
        assert cvv.docker_repository_count == 1
        # Check to see if a CV with a Podman Repo can have it's repositories' metadata republished.
        assert cvv.republish_repositories()
        # Check to see if Podman Repos can be filtered by Tag
        cv_filter = module_target_sat.api.DockerContentViewFilter(
            content_view=cv,
            inclusion=False,
        ).create()
        module_target_sat.api.ContentViewFilterRule(
            content_view_filter=cv_filter, name='latest'
        ).create()
        cv.publish()
        cv = cv.read()
        cvv = cv.read().version[0].read()
        assert cvv.docker_tag_count == 0
        assert cvv.docker_repository_count == 1
        # Check to see if Podman Repos can be deleted, and CVs behave properly
        with pytest.raises(HTTPError):
            repo.delete()
        # assert repo can be deleted with remove_from_content_view_versions = True
        assert repo.delete_with_args(data={'remove_from_content_view_versions': True})
        cvv = cv.read().version[0].read()
        assert cvv.docker_tag_count == 0
        assert cvv.docker_repository_count == 0

    def test_podman_push_existing_tag(
        self, module_target_sat, module_registered_podman_contenthost, module_product, module_org
    ):
        """Push two different container images to the same product with the same tag.

        :id: 85be56e4-c6ad-414d-be0c-19c5ccf94bca

        :steps:
            1. Using podman, pull two images with different contents (different SHA hashes).
            2. Push image one to a specific product with a specific tag.
            3. Push image two to the same product and tag.

        :expectedresults: When the second image is pushed, a second docker manifest is created on
            the product. The oldest manifest's tag will be destroyed, and the new manifest will have that tag.

        :Verifies: SAT-38954
        """
        image_name = 'fedora'
        image_tag = 'test_tag'
        image_1 = f'{image_name}:latest'
        image_2 = f'{image_name}:41'
        assert (
            module_registered_podman_contenthost.execute(
                f'podman pull {FEDORA_REGISTRY}/{image_1}'
            ).status
            == 0
        )
        assert (
            module_registered_podman_contenthost.execute(
                f'podman pull {FEDORA_REGISTRY}/{image_2}'
            ).status
            == 0
        )
        image_1_id = module_registered_podman_contenthost.execute(f'podman images {image_1} -q')
        assert image_1_id
        image_2_id = module_registered_podman_contenthost.execute(f'podman images {image_2} -q')
        assert image_2_id
        # Podman pushes require lowercase org and product labels
        distribution_path = (
            f'{(module_org.label)}/{(module_product.label)}/{image_name}:{image_tag}'.lower()
        )
        # Push both repos
        creds = f'{settings.server.admin_username}:{settings.server.admin_password}'
        result = module_registered_podman_contenthost.execute(
            f'podman push --creds {creds} {image_1_id.stdout.strip()} {module_target_sat.hostname}/{distribution_path}'
        )
        assert result.status == 0, result.stderr
        result = module_registered_podman_contenthost.execute(
            f'podman push --creds {creds} {image_2_id.stdout.strip()} {module_target_sat.hostname}/{distribution_path}'
        )
        assert result.status == 0, result.stderr
        repos = {
            module_target_sat.api.Repository(id=r.id).read().name: r
            for r in module_product.read().repository
        }
        manifests = module_target_sat.api.Repository(id=repos[image_name].id).docker_manifests()[
            'results'
        ]
        # Verify exactly one manifest has the test tag and no other manifest does.
        tagged = next(m for m in manifests if any(t['name'] == image_tag for t in m['tags']))
        assert tagged
        assert not any(
            t['name'] == image_tag for m in manifests if m is not tagged for t in m['tags']
        )
        # Check that the appropriate message is logged (install-method-aware)
        log_message = f"Removing 1 duplicate docker tag associations in repository '{image_name}'"
        assert module_target_sat.grep_foreman_log(log_message).status == 0

    def test_cosign_sign_pushed_image(
        self,
        request,
        module_target_sat,
        module_registered_podman_contenthost,
        module_product,
        module_org,
    ):
        """Sign a container image in Satellite's registry using cosign.

        :id: 67cb92ef-3133-46fe-95cb-740edf3413a3

        :steps:
            1. Pull a container image and push it to Satellite's registry.
            2. Install cosign and generate a signing key pair.
            3. Sign the image with ``cosign sign --signing-config <no-tlog> --key``.
            4. Verify the signature with ``cosign verify --key``.

        :expectedresults: The image is signed and the signature is verified
            successfully.

        :Verifies: SAT-41872

        :CaseImportance: High
        """
        image_name = 'fedora'
        repo_path = f'{module_org.label}/{module_product.label}/{image_name}'.lower()
        image_ref = f'{module_target_sat.hostname}/{repo_path}'
        key_dir = '/tmp/cosign-test'
        digest_file = '/tmp/cosign-push-digest'
        request.addfinalizer(
            lambda: module_registered_podman_contenthost.execute(f'rm -rf {key_dir} {digest_file}')
        )

        # cosign is fetched from GitHub via curl, which needs the system proxy on IPv6-only hosts
        module_registered_podman_contenthost.enable_ipv6_system_proxy()

        # Log in to Satellite's registry so cosign can inherit the credentials
        result = module_registered_podman_contenthost.execute(
            f'podman login -u {settings.server.admin_username}'
            f' -p {settings.server.admin_password} {module_target_sat.hostname}'
        )
        assert result.status == 0, f'podman login failed: {result.stderr}'

        # Pull and push a container image to Satellite's registry
        result = module_registered_podman_contenthost.execute(
            f'podman pull {FEDORA_REGISTRY}/{image_name}'
        )
        assert result.status == 0, f'podman pull failed: {result.stderr}'
        pull_image_id = module_registered_podman_contenthost.execute(
            f'podman images {FEDORA_REGISTRY}/{image_name}:latest -q'
        ).stdout.strip()
        assert pull_image_id, f'Could not find image ID for {FEDORA_REGISTRY}/{image_name}'
        result = module_registered_podman_contenthost.execute(
            f'podman push --digestfile {digest_file} {pull_image_id} {image_ref}'
        )
        assert result.status == 0, f'podman push failed: {result.stderr}'

        # Build a digest reference for cosign (it requires digest, not tag)
        digest = module_registered_podman_contenthost.execute(f'cat {digest_file}').stdout.strip()
        image_ref_digest = f'{image_ref}@{digest}'

        # Install the cosign static binary. The version-less release asset is served via a
        # github.com redirect (not the rate-limited api.github.com), so no API call is needed.
        result = module_registered_podman_contenthost.execute(
            'command -v cosign || {'
            ' curl -fsSL -o /usr/local/bin/cosign'
            ' https://github.com/sigstore/cosign/releases/latest/download/cosign-linux-amd64'
            ' && chmod +x /usr/local/bin/cosign; }'
        )
        assert result.status == 0, f'cosign installation failed: {result.stderr}'
        module_registered_podman_contenthost.execute(f'rm -rf {key_dir} && mkdir {key_dir}')
        result = module_registered_podman_contenthost.execute(
            f'cd {key_dir} && COSIGN_PASSWORD="" cosign generate-key-pair'
        )
        assert result.status == 0, f'cosign key generation failed: {result.stderr}'

        # Create a signing config with no services (disables tlog upload)
        result = module_registered_podman_contenthost.execute(
            f'cosign signing-config create --out {key_dir}/signing-config.json'
        )
        assert result.status == 0, f'cosign signing-config create failed: {result.stderr}'

        # Sign the image by digest
        result = module_registered_podman_contenthost.execute(
            f'COSIGN_PASSWORD="" cosign sign'
            f' --signing-config {key_dir}/signing-config.json'
            f' --key {key_dir}/cosign.key {image_ref_digest}'
        )
        assert result.status == 0, f'cosign sign failed: {result.stderr}'

        # Verify the signature
        result = module_registered_podman_contenthost.execute(
            f'cosign verify --insecure-ignore-tlog=true'
            f' --key {key_dir}/cosign.pub {image_ref_digest}'
        )
        assert result.status == 0, f'cosign verify failed: {result.stderr}'
