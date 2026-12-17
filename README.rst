Robottelo
=========

.. image:: https://codecov.io/gh/SatelliteQE/robottelo/branch/master/graph/badge.svg
  :target: https://codecov.io/gh/SatelliteQE/robottelo

.. image:: https://api.travis-ci.org/SatelliteQE/robottelo.svg?branch=master
  :target: https://travis-ci.org/SatelliteQE/robottelo

.. image:: https://img.shields.io/pypi/pyversions/robottelo.svg
  :target: https://pypi.org/project/robottelo

.. image:: https://img.shields.io/pypi/l/robottelo.svg
  :target: https://pypi.org/project/robottelo

.. image:: https://readthedocs.org/projects/robottelo/badge/?version=latest
  :target: https://robottelo.readthedocs.io/en/latest/?badge=latest

.. image:: https://github.com/SatelliteQE/robottelo/workflows/update_robottelo_image/badge.svg
   :alt: update_robottelo_image build status on GitHub Actions
   :target: https://github.com/SatelliteQE/robottelo/actions

`Robottelo`_ is a test suite which exercises `The Foreman`_. All tests are
automated, suited for use in a continuous integration environment, and `data
driven`_. There are three types of tests:

* UI tests, which use `airgun`_ with the configured browser backend
  (`Playwright`_ for the migration path).
* CLI tests, which rely on `ssh2-python`_.
* API tests, which rely on `Requests`_ through `nailgun`_.

Local development environment
-----------------------------

Create the project virtual environment ``.venv`` and install the required
and optional dependencies with::

    ./setup-environment
    source .venv/bin/activate

The script reuses an existing environment instead of recreating it, so you can
rerun it to refresh the dependencies. If a virtual environment is already
activated, the dependencies are installed into that one.

This sets up only the project-local Python environment. Jenkins configuration,
Vault credentials, Manifester settings, Broker credentials, and the Satellite
target must still be configured for the local environment.

The `full documentation
<http://robottelo.readthedocs.org/en/latest/index.html>`_ is available on
ReadTheDocs. It can also be generated locally::

    pip install -r requirements.txt
    pip install -r requirements-optional.txt
    make docs

.. _data driven: http://en.wikipedia.org/wiki/Data-driven_testing
.. _ssh2-python: https://pypi.org/project/ssh2-python/
.. _Requests: http://docs.python-requests.org/en/latest/
.. _Robottelo: https://github.com/SatelliteQE/robottelo
.. _airgun: https://github.com/SatelliteQE/airgun
.. _nailgun: https://github.com/SatelliteQE/nailgun
.. _The Foreman: http://theforeman.org/
.. _Playwright: https://playwright.dev/
