"""Tests for the ``smart_proxies`` paths.

:Requirement: Smartproxy

:CaseAutomation: Automated

:CaseComponent: ForemanProxy

:Team: Endeavour

:CaseImportance: Critical

"""

from urllib.parse import urlsplit

from fauxfactory import gen_string, gen_url
import pytest
from requests import HTTPError

from robottelo.config import user_nailgun_config


@pytest.mark.e2e
@pytest.mark.upgrade
def test_positive_update_capsule(request, target_sat, module_capsule_configured_ansible):
    """Update various capsule properties

    :id: a3d3eaa9-ed8d-42e6-9c83-20251e5ca9af

    :steps:
        1. Get deployed capsule with Ansible enabled from fixture
        2. Refresh features and verify Ansible is advertised
        3. Update capsule organization
        4. Update capsule location
        5. Update capsule name

    :expectedresults: All capsule properties are updated

    :bz: 2077824

    :customerscenario: true
    """
    new_name = f'{gen_string("alpha")}-{module_capsule_configured_ansible.hostname}'
    capsule = (
        target_sat.api.SmartProxy()
        .search(query={'search': f'name = {module_capsule_configured_ansible.hostname}'})[0]
        .read()
    )
    original_values = {
        field: getattr(capsule, field) for field in ('name', 'organization', 'location')
    }

    @request.addfinalizer
    def _restore_capsule():
        target_sat.api.SmartProxy(id=capsule.id, **original_values).update(list(original_values))

    # refresh features
    features = capsule.refresh()
    assert 'Ansible' in {feature['name'] for feature in features['features']}

    # update organizations
    organizations = [target_sat.api.Organization().create() for _ in range(2)]
    capsule.organization = organizations
    capsule = capsule.update(['organization'])
    assert {org.id for org in capsule.organization} == {org.id for org in organizations}

    # update locations
    locations = [target_sat.api.Location().create() for _ in range(2)]
    capsule.location = locations
    capsule = capsule.update(['location'])
    assert {loc.id for loc in capsule.location} == {loc.id for loc in locations}

    # update name
    capsule.name = new_name
    capsule = capsule.update(['name'])
    assert capsule.name == new_name

    # searching for non-default capsule BZ#2077824
    capsules = target_sat.api.SmartProxy().search(query={'search': 'id != 1'})
    assert len(capsules) > 0
    assert capsule.url in [cps.url for cps in capsules]
    assert capsule.name in [cps.name for cps in capsules]


@pytest.mark.skip_if_not_set('fake_capsules')
def test_negative_create_with_url(target_sat):
    """Capsule creation with random URL

    :id: e48a6260-97e0-4234-a69c-77bbbcde85d6

    :expectedresults: Proxy is not created
    """
    # Create a random proxy
    with pytest.raises(HTTPError) as context:
        target_sat.api.SmartProxy(url=gen_url(scheme='https')).create()
    assert 'Unable to communicate' in context.value.response.text


@pytest.mark.skip_if_not_set('fake_capsules')
@pytest.mark.upgrade
def test_positive_delete(target_sat):
    """Capsule deletion

    :id: 872bf12e-736d-43d1-87cf-2923966b59d0

    :expectedresults: Capsule is deleted

    :BZ: 1398695
    """
    proxy_url = target_sat.nailgun_smart_proxy.url
    proxy_port = urlsplit(proxy_url).port
    assert proxy_port is not None, f'Smart Proxy URL must specify a port: {proxy_url}'
    new_port = target_sat.available_capsule_port
    with target_sat.default_url_on_new_port(proxy_port, new_port) as url:
        proxy = target_sat.api.SmartProxy(url=url).create()
        proxy.delete()
    with pytest.raises(HTTPError):
        proxy.read()


@pytest.mark.skip_if_not_set('fake_capsules')
def test_positive_update_url(request, target_sat):
    """Capsule url updated

    :id: 0305fd54-4e0c-4dd9-a537-d342c3dc867e

    :expectedresults: Capsule has the url updated
    """
    # Create fake capsule with name
    name = gen_string('alpha')
    proxy_url = target_sat.nailgun_smart_proxy.url
    proxy_port = urlsplit(proxy_url).port
    assert proxy_port is not None, f'Smart Proxy URL must specify a port: {proxy_url}'
    port = target_sat.available_capsule_port
    with target_sat.default_url_on_new_port(proxy_port, port) as url:
        proxy = target_sat.api.SmartProxy(url=url, name=name).create()
        request.addfinalizer(proxy.delete)
        assert proxy.name == name
    # Open another tunnel to update url
    new_port = target_sat.available_capsule_port
    with target_sat.default_url_on_new_port(proxy_port, new_port) as url:
        proxy.url = url
        proxy = proxy.update(['url'])
        assert proxy.url == url


@pytest.mark.foreman_installer
@pytest.mark.skip_if_not_set('fake_capsules')
@pytest.mark.upgrade
def test_positive_import_puppet_classes(
    request,
    session_puppet_enabled_sat,
    puppet_proxy_port_range,
    module_puppet_org,
    module_puppet_loc,
):
    """Import puppet classes from proxy for admin and non-admin user

    :id: 385efd1b-6146-47bf-babf-0127ce5955ed

    :expectedresults: Puppet classes are imported from proxy

    :CaseComponent: Puppet

    :BZ: 1398695, 2142555

    :customerscenario: true
    """
    puppet_sat = session_puppet_enabled_sat
    update_msg = (
        'Successfully updated environment and puppetclasses from the on-disk puppet installation'
    )
    no_update_msg = 'No changes to your environments detected'
    # Create role, add permissions and create non-admin user
    user_login = gen_string('alpha')
    user_password = gen_string('alpha')
    role = puppet_sat.api.Role().create()
    puppet_sat.api_factory.create_role_permissions(
        role,
        {
            'ForemanPuppet::Puppetclass': [
                'view_puppetclasses',
                'create_puppetclasses',
                'import_puppetclasses',
            ]
        },
    )
    user = puppet_sat.api.User(
        role=[role],
        admin=True,
        login=user_login,
        password=user_password,
        organization=[module_puppet_org],
        location=[module_puppet_loc],
    ).create()
    request.addfinalizer(user.delete)
    request.addfinalizer(role.delete)

    new_port = puppet_sat.available_capsule_port
    with puppet_sat.default_url_on_new_port(9090, new_port) as url:
        proxy = puppet_sat.api.SmartProxy(url=url).create()

        result = proxy.import_puppetclasses()
        assert result['message'] in [update_msg, no_update_msg]
        # Import puppetclasses with environment
        result = proxy.import_puppetclasses(environment='production')
        assert result['message'] in [update_msg, no_update_msg]

        # Non-Admin user with access to import_puppetclasses
        user_cfg = user_nailgun_config(user_login, user_password)
        user_cfg.url = f'https://{puppet_sat.hostname}'
        user_proxy = puppet_sat.api.SmartProxy(server_config=user_cfg, id=proxy.id).read()

        result = user_proxy.import_puppetclasses()
        assert result['message'] in [update_msg, no_update_msg]
        # Import puppetclasses with environment
        result = user_proxy.import_puppetclasses(environment='production')
        assert result['message'] in [update_msg, no_update_msg]

    request.addfinalizer(puppet_sat.api.SmartProxy(id=proxy.id).delete)
