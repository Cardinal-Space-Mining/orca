'''A known machine whose SSH server refuses this laptop's key: the link
remembers the route, and the key goes there from a local terminal, after
which the machine reconnects.'''

import types
import unittest

from backend.discovery import Discovery
from backend.inventory import Machine, Route
from backend.link import MachineLink


class FakeOrca:

    def __init__(self):
        self.published = []
        self.links_by_id = {}
        self.finder = types.SimpleNamespace(
            book=types.SimpleNamespace(snapshot=lambda machine_id: []))

    def publish(self, kind, data):
        self.published.append((kind, data))

    def jumpRouteFor(self, route):
        return None


def robotMac():
    return Machine(id='robot-mac', label='Robot mac', routes=[
        Route(host='10.180.0.76', user='lance',
              host_key_alias='robot-mac.orchestrator'),
        Route(host='10.11.11.60', user='lance',
              host_key_alias='robot-mac.orchestrator')])


class KeyRejectedTest(unittest.TestCase):

    def test_denied_route_is_offered_for_a_key(self):
        orca = FakeOrca()
        link = MachineLink(orca, robotMac())
        denied, timed_out = link.machine.routes
        link.recordRouteErrors([
            (denied, 'lance@10.180.0.76: Permission denied '
                     '(publickey,password,keyboard-interactive).'),
            (timed_out, 'ssh: connect to host 10.11.11.60 port 22: '
                        'Connection timed out')])
        self.assertIs(link.key_rejected_route, denied)
        self.assertEqual(link.state['connection']['key_rejected'],
                         {'route': 'direct · 10.180.0.76',
                          'target': 'lance@10.180.0.76'})

    def test_other_failures_offer_nothing(self):
        link = MachineLink(FakeOrca(), robotMac())
        link.key_rejected_route = link.machine.routes[0]
        link.recordRouteErrors([(route, 'Connection timed out')
                                for route in link.machine.routes])
        self.assertIsNone(link.key_rejected_route)
        self.assertIsNone(link.state['connection']['key_rejected'])

    def test_key_command_targets_the_route_with_its_host_key_name(self):
        orca = FakeOrca()
        argv = Discovery(orca).keyCommandFor(robotMac().routes[0])
        script = argv[-1]
        self.assertIn('ssh-copy-id', script)
        self.assertIn('lance@10.180.0.76', script)
        self.assertIn('HostKeyAlias=robot-mac.orchestrator', script)
        self.assertNotIn('BatchMode', script)

    def test_machine_reconnects_when_the_key_terminal_ends(self):
        orca = FakeOrca()
        local = MachineLink(orca, Machine(id='local', label='Laptop',
                                          is_local=True))
        robot = MachineLink(orca, robotMac())
        orca.links_by_id = {'local': local, 'robot-mac': robot}
        reconnects = []
        robot.requestReconnect = lambda: reconnects.append('robot-mac')
        local.key_terminals['t1'] = 'robot-mac'
        local.onEvent('terminal.exit', {'terminal_id': 't1',
                                        'exit_code': 0})
        self.assertEqual(reconnects, ['robot-mac'])
        self.assertEqual(local.key_terminals, {})


if __name__ == '__main__':
    unittest.main()
