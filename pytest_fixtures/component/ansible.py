from contextlib import ExitStack

import awxkit
from box import Box
from fauxfactory import gen_string
import pytest
from wait_for import wait_for

from robottelo.cli.ansible import Ansible
from robottelo.config import settings


@pytest.fixture(scope="session")
def import_ansible_roles(default_smart_proxy):
    """Import ansible roles to default_smart_proxy for tests"""
    Ansible.roles_import({'proxy-id': default_smart_proxy.id})
    Ansible.variables_import({'proxy-id': default_smart_proxy.id})


@pytest.fixture
def aap_resources():
    """Give each invocation its own Controller resources and clean up partial setup."""
    client = awxkit.api.client.Connection(f'https://{settings.AAP_INTEGRATION.AAP25_FQDN}/')
    client.login(settings.AAP_INTEGRATION.USERNAME, settings.AAP_INTEGRATION.PASSWORD)
    api_base = '/api/controller/v2/'

    def read(url, **query):
        response = client.get(url, query_parameters=query)
        response.raise_for_status()
        return response.json()

    def delete(resource):
        jobs_key = {'inventory_source': 'inventory_updates', 'job_template': 'jobs'}.get(
            resource['type']
        )
        if jobs_key:
            wait_for(
                lambda: (
                    read(resource['related'][jobs_key], status__in='new,pending,waiting,running')[
                        'count'
                    ]
                    == 0
                ),
                timeout=180,
                delay=5,
            )
        response = client.delete(resource['url'])
        response.raise_for_status()
        if response.status_code == 202:

            def removed():
                response = client.get(resource['url'])
                if response.status_code == 404:
                    return True
                response.raise_for_status()
                return False

            wait_for(removed, timeout=180, delay=5)

    with ExitStack() as cleanup:
        cleanup.callback(client.logout)

        def create(url, payload):
            response = client.post(url, json=payload)
            response.raise_for_status()
            resource = response.json()
            cleanup.callback(delete, resource)
            return resource

        inventories = read(
            f'{api_base}inventories/', name=settings.AAP_INTEGRATION.satellite_inventory
        )['results']
        assert len(inventories) == 1, 'Expected one configured Satellite inventory template'
        inventory_template = inventories[0]
        credentials = read(
            f'{api_base}credentials/', name=settings.AAP_INTEGRATION.satellite_credentials
        )['results']
        assert len(credentials) == 1, 'Expected one configured Satellite credential template'
        sources = read(inventory_template['related']['inventory_sources'], source='satellite6')[
            'results'
        ]
        assert len(sources) == 1, 'Expected one Satellite inventory source template'
        source_template = sources[0]

        name = f'robottelo-aap-{gen_string("alphanumeric", 12)}'
        credential = create(credentials[0]['related']['copy'], {'name': name})
        inventory = create(
            f'{api_base}inventories/',
            {
                'name': name,
                'organization': inventory_template['organization'],
                'variables': inventory_template['variables'],
            },
        )
        source = create(
            f'{api_base}inventory_sources/',
            {
                **{
                    key: source_template[key]
                    for key in (
                        'source',
                        'source_vars',
                        'execution_environment',
                        'overwrite',
                        'overwrite_vars',
                        'host_filter',
                        'enabled_var',
                        'enabled_value',
                        'limit',
                        'update_on_launch',
                        'update_cache_timeout',
                        'timeout',
                        'verbosity',
                    )
                },
                'name': name,
                'inventory': inventory['id'],
                'credential': credential['id'],
            },
        )
        yield Box(
            client=client, credential=credential, inventory=inventory, source=source, create=create
        )
