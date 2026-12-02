'''Adding a device found on a network as another route of a known machine:
only once its host key shows it is that machine.'''

import asyncio
import json
import os
import tempfile
import types
import unittest
from unittest import mock

from backend import discovery as discovery_module
from backend.discovery import Discovery
from backend.inventory import Machine, Route
from backend.runs import PlanError

ROBOT_KEY = 'robot-mac.orchestrator ssh-ed25519 AAAArobot'
OTHER_KEY = '10.180.0.99 ssh-ed25519 AAAAother'


class FakeOrca:

    def __init__(self, paths, machine):
        self.paths = paths
        self.links_by_id = {machine.id: types.SimpleNamespace(
            machine=machine)}
        self.links = list(self.links_by_id.values())
        self.workspace_root = None
        self.saved = []
        self.finder = types.SimpleNamespace(forgetKnownHosts=lambda: None)

    def jumpRouteFor(self, route):
        return None

    async def saveInventory(self, scope, entries):
        with open(self.paths[scope], 'w') as file:
            json.dump({'machines': entries}, file)
        self.saved.append(scope)
        return {'path': self.paths[scope]}


def robotMac(alias='robot-mac.orchestrator'):
    return Machine(id='robot-mac', label='Robot mac',
                   host_key_alias=alias, routes=[
                       Route(host='10.11.11.60', user='lance',
                             host_key_alias=alias)])


class AddRouteTest(unittest.TestCase):

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.paths = {scope: os.path.join(self.directory.name, scope + '.json')
                      for scope in ('user', 'project')}
        with open(self.paths['user'], 'w') as file:
            json.dump({'machines': []}, file)
        with open(self.paths['project'], 'w') as file:
            json.dump({'machines': [{
                'id': 'robot-mac', 'user': 'lance',
                'host_key_alias': 'robot-mac.orchestrator',
                'routes': [{'host': '10.11.11.60'}]}]}, file)
        self.trusted = {}  # known_hosts name -> key data
        self.offered = ROBOT_KEY
        self.trusted_now = []
        patches = [
            mock.patch.object(discovery_module, 'inventoryScopes',
                              lambda root: self.paths),
            mock.patch.object(discovery_module, 'scanHostKeys',
                              self.scan),
            mock.patch.object(discovery_module, 'knownKeys', self.known),
            mock.patch.object(discovery_module, 'trustHostKeys',
                              lambda name, keys: self.trusted_now.append(
                                  name)),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self.directory.cleanup()

    async def scan(self, route, jumpRouteFor):
        self.scanned_route = route
        return {'route': route.describe(),
                'name': route.host_key_alias or route.host,
                'keys': [self.offered],
                'fingerprints': ['256 SHA256:' + self.offered[-5:]]}

    async def known(self, name):
        return {self.trusted[name]} if name in self.trusted else set()

    def projectRoutes(self):
        with open(self.paths['project']) as file:
            return json.load(file)['machines'][0]['routes']

    def run_(self, coroutine):
        return asyncio.run(coroutine)

    def test_same_key_adds_the_route_to_the_machines_own_file(self):
        self.trusted['robot-mac.orchestrator'] = 'AAAArobot'
        discovery = Discovery(FakeOrca(self.paths, robotMac()))
        request = {'machine_id': 'robot-mac', 'address': '10.180.0.76'}
        checked = self.run_(discovery.routeCheck(request))
        self.assertEqual(checked['status'], 'trusted')
        self.assertFalse(checked['exists'])
        self.assertEqual(self.scanned_route.user, 'lance')
        saved = self.run_(discovery.addRoute(request))
        self.assertEqual(saved['scope'], 'project')
        self.assertEqual(self.projectRoutes(), [
            {'host': '10.11.11.60'}, {'host': '10.180.0.76'}])
        self.assertEqual(self.trusted_now, [])

    def test_another_machines_key_is_refused(self):
        self.trusted['robot-mac.orchestrator'] = 'AAAArobot'
        self.offered = OTHER_KEY
        discovery = Discovery(FakeOrca(self.paths, robotMac()))
        request = {'machine_id': 'robot-mac', 'address': '10.180.0.99'}
        self.assertEqual(self.run_(discovery.routeCheck(request))['status'],
                         'different')
        with self.assertRaises(PlanError):
            self.run_(discovery.addRoute(request))
        self.assertEqual(self.projectRoutes(), [{'host': '10.11.11.60'}])

    def test_unknown_key_needs_the_fingerprints_that_were_shown(self):
        discovery = Discovery(FakeOrca(self.paths, robotMac()))
        request = {'machine_id': 'robot-mac', 'address': '10.180.0.76'}
        checked = self.run_(discovery.routeCheck(request))
        self.assertEqual(checked['status'], 'unknown')
        with self.assertRaises(PlanError):
            self.run_(discovery.addRoute(dict(request, fingerprints=['x'])))
        self.run_(discovery.addRoute(
            dict(request, fingerprints=checked['fingerprints'])))
        self.assertEqual(self.trusted_now, ['robot-mac.orchestrator'])
        self.assertEqual(self.projectRoutes()[-1], {'host': '10.180.0.76'})

    def test_without_an_alias_the_route_keeps_the_first_address_name(self):
        self.trusted['10.11.11.60'] = 'AAAArobot'
        machine = Machine(id='robot-mac', label='Robot mac', routes=[
            Route(host='10.11.11.60', user='lance')])
        discovery = Discovery(FakeOrca(self.paths, machine))
        self.run_(discovery.addRoute(
            {'machine_id': 'robot-mac', 'address': '10.180.0.76'}))
        self.assertEqual(self.projectRoutes()[-1],
                         {'host': '10.180.0.76',
                          'host_key_alias': '10.11.11.60'})

    def test_an_existing_route_is_not_added_twice(self):
        self.trusted['robot-mac.orchestrator'] = 'AAAArobot'
        discovery = Discovery(FakeOrca(self.paths, robotMac()))
        request = {'machine_id': 'robot-mac', 'address': '10.11.11.60'}
        self.assertTrue(self.run_(discovery.routeCheck(request))['exists'])
        with self.assertRaises(PlanError):
            self.run_(discovery.addRoute(request))


if __name__ == '__main__':
    unittest.main()
